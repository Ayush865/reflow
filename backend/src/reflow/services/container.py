"""Shared wiring for the API and the worker."""

from __future__ import annotations

from collections.abc import Iterable
from threading import Lock

import yaml
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from reflow.catalog.metadata import IcebergMetadata
from reflow.catalog.nessie import NessieClient
from reflow.domain.errors import ManifestError
from reflow.domain.estimation.facts import TableFacts
from reflow.domain.estimation.optimizer import ResourceProfile
from reflow.domain.fingerprint import fingerprint
from reflow.domain.logic import LogicTimeline
from reflow.persistence.db import Database, audit
from reflow.persistence.models import ContractRow, ContractVersionRow, ModelRow, SnapshotRow
from reflow.registry.loader import Registry, load_registry
from reflow.registry.manifest import ModelSpec
from reflow.settings import Settings


class Services:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = Database(settings.database_url)
        self.nessie = NessieClient(settings.nessie_url)
        self.metadata = IcebergMetadata(settings)
        self.profile = ResourceProfile.model_validate(
            yaml.safe_load(settings.resource_profile.read_text())
        )
        self._registry: Registry | None = None
        self._lock = Lock()

    def registry(self) -> Registry:
        """Manifests from disk plus the logic timelines that publishes have advanced.

        Re-read on every call: another process may have published, and the files are small.
        """
        with self.db.session() as s:
            rows = {r.model_id: r for r in s.scalars(select(ModelRow))}
        base = load_registry(self.settings.models_dir, self.settings.entrypoint_prefixes)
        timelines = {
            m: LogicTimeline.from_json(row.logic_timeline, base.models[m].partition_type)
            for m, row in rows.items()
            if row.logic_timeline and m in base.logic
        }
        registry = load_registry(
            self.settings.models_dir, self.settings.entrypoint_prefixes, timelines
        )
        with self._lock:
            self._registry = registry
        return registry

    def sync_registry(self, actor: str = "system") -> Registry:
        """Persist models and contracts. Refuses a contract edited without a version bump."""
        registry = self.registry()
        with self.db.session() as s:
            for model in registry.models.values():
                values = {
                    "enabled": model.enabled,
                    "layer": model.layer,
                    "spec": model.model_dump(mode="json"),
                    "registry_fingerprint": registry.fingerprint,
                }
                # The timeline belongs to publishing. Writing back the copy read above could undo
                # a publish that happened in between.
                s.execute(
                    insert(ModelRow)
                    .values(model_id=model.model_id, **values)
                    .on_conflict_do_update(index_elements=["model_id"], set_=values)
                )
            # Kept, not deleted: if the manifest comes back, so must its logic timeline.
            s.execute(
                update(ModelRow)
                .where(ModelRow.model_id.not_in(registry.models))
                .values(enabled=False)
            )
            live = set()
            for model in registry.models.values():
                for dep in model.dependencies:
                    contract = dep.contract
                    live.add(contract.contract_id)
                    body = contract.model_dump(mode="json")
                    digest = fingerprint([dep.model_id, model.model_id, body])
                    head = s.get(ContractRow, contract.contract_id)
                    if head is None:
                        head = ContractRow(
                            contract_id=contract.contract_id,
                            upstream=dep.model_id,
                            downstream=model.model_id,
                            current_version=contract.version,
                        )
                        s.add(head)
                        s.flush()
                    version = s.get(ContractVersionRow, (contract.contract_id, contract.version))
                    if version is not None and version.content_hash != digest:
                        raise ManifestError(
                            f"Contract '{contract.contract_id}' changed but is still version "
                            f"{contract.version}. Raise its version so past plans stay readable.",
                            contract_id=contract.contract_id,
                        )
                    if version is None:
                        s.add(
                            ContractVersionRow(
                                contract_id=contract.contract_id,
                                version=contract.version,
                                content_hash=digest,
                                body=body,
                                effective_at=contract.effective_at,
                            )
                        )
                        audit(
                            s,
                            "contract.registered",
                            actor=actor,
                            contract_id=contract.contract_id,
                            version=contract.version,
                        )
                    head.upstream, head.downstream = dep.model_id, model.model_id
                    head.current_version, head.active = contract.version, True
            for row in s.scalars(select(ContractRow).where(ContractRow.contract_id.not_in(live))):
                row.active = False
        return registry

    def facts(self, catalog_hash: str, models: Iterable[ModelSpec]) -> dict[str, TableFacts]:
        specs = list(models)
        facts = self.metadata.facts(catalog_hash, specs)
        rows = []
        for model_id, f in facts.items():
            total = f.total(f.partitions)
            rows.append(
                {
                    "catalog_hash": catalog_hash,
                    "model_id": model_id,
                    "snapshot_id": f.version.snapshot_id,
                    "partition_spec": f.version.partition_spec,
                    "partitions": len(f.stats),
                    "files": total.files,
                    "bytes": total.bytes,
                    "rows": total.rows,
                }
            )
        if rows:
            with self.db.session() as s:
                s.execute(insert(SnapshotRow).values(rows).on_conflict_do_nothing())
        return facts
