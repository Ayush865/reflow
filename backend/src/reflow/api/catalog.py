"""Models, lineage, contracts, key indexes and table partitions."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from reflow.api.deps import Actor, ServicesDep, as_dict
from reflow.api.schemas import ContractsValidate, IndexLookupIn, IndexRebuild
from reflow.domain.errors import PlanningError
from reflow.domain.estimation.facts import TableFacts
from reflow.domain.impact.partitions import label
from reflow.domain.index import index_problem
from reflow.domain.keys import display_key, normalize_key
from reflow.domain.planning.document import Partitions
from reflow.execution.queue import enqueue
from reflow.index.service import latest, make_resolver, required_indexes, to_meta
from reflow.persistence.db import audit
from reflow.persistence.models import ContractRow, ContractVersionRow, KeyIndexRow
from reflow.registry.loader import Registry, build_registry, parse_manifest
from reflow.registry.manifest import ModelSpec
from reflow.services.container import Services

router = APIRouter(tags=["catalog"])


def _head_facts(
    services: Services, registry: Registry, only: str | None = None
) -> tuple[str, dict[str, TableFacts]]:
    head = services.nessie.head(services.settings.production_branch)
    wanted = [m for m in registry.models.values() if only is None or m.model_id == only]
    return head, services.facts(head, wanted)


def _model(model: ModelSpec, registry: Registry, facts: TableFacts | None) -> dict[str, Any]:
    timeline = registry.logic.get(model.model_id)
    exists = facts is not None and facts.version.snapshot_id is not None
    total = facts.total(facts.partitions) if facts is not None and exists else None
    return {
        **model.model_dump(mode="json"),
        "logic_timeline": timeline.to_json() if timeline else None,
        "upstream": [d.model_id for d in model.dependencies],
        "downstream": sorted(
            m.model_id
            for m in registry.models.values()
            if model.model_id in {d.model_id for d in m.dependencies}
        ),
        "table": None
        if facts is None or total is None
        else {
            "snapshot_id": str(facts.version.snapshot_id),
            "partitions": Partitions.of(facts.partitions).model_dump(mode="json"),
            "files": total.files,
            "bytes": total.bytes,
            "rows": total.rows,
        },
    }


@router.get("/models")
def models(services: ServicesDep) -> dict[str, Any]:
    registry = services.registry()
    head, facts = _head_facts(services, registry)
    return {
        "catalog_hash": head,
        "registry_fingerprint": registry.fingerprint,
        "models": [_model(m, registry, facts.get(m.model_id)) for m in registry.ordered()],
    }


@router.post("/models/reload")
def reload(services: ServicesDep, actor: Actor = "local-user") -> dict[str, Any]:
    """Re-read manifests from disk and register new contract versions."""
    registry = services.sync_registry(actor)
    return {"registry_fingerprint": registry.fingerprint, "models": len(registry.models)}


@router.get("/models/{model_id}")
def model(model_id: str, services: ServicesDep) -> dict[str, Any]:
    registry = services.registry()
    spec = registry.get(model_id)
    _, facts = _head_facts(services, registry, model_id)
    return _model(spec, registry, facts.get(model_id))


@router.get("/lineage")
def lineage(services: ServicesDep) -> dict[str, Any]:
    registry = services.registry()
    return {
        "nodes": [
            {"model_id": m.model_id, "layer": m.layer, "kind": m.kind.value}
            for m in registry.ordered()
        ],
        "edges": [
            {
                "upstream": d.model_id,
                "downstream": m.model_id,
                "contract_id": d.contract.contract_id,
                "contract_version": d.contract.version,
                "rule": d.contract.rule.model_dump(mode="json"),
            }
            for m in registry.ordered()
            for d in m.dependencies
        ],
    }


@router.get("/contracts")
def contracts(services: ServicesDep) -> list[dict[str, Any]]:
    with services.db.session() as s:
        heads = s.scalars(select(ContractRow).order_by(ContractRow.contract_id)).all()
        versions = s.scalars(select(ContractVersionRow).order_by(ContractVersionRow.version)).all()
    return [
        {**as_dict(h), "versions": [as_dict(v) for v in versions if v.contract_id == h.contract_id]}
        for h in heads
    ]


@router.post("/contracts/validate")
def validate_contracts(body: ContractsValidate, services: ServicesDep) -> dict[str, Any]:
    """Check a manifest against the live registry. Nothing is registered; files are the source."""
    registry = services.registry()
    proposed = parse_manifest(body.manifest, "request body")
    merged = {**registry.models, **{m.model_id: m for m in proposed}}
    checked = build_registry(
        list(merged.values()), services.settings.entrypoint_prefixes, registry.logic
    )
    return {"valid": True, "models": [m.model_id for m in proposed], "order": checked.dag.order}


@router.get("/tables/{model_id}/partitions")
def partitions(model_id: str, services: ServicesDep) -> dict[str, Any]:
    registry = services.registry()
    registry.get(model_id)
    head, facts = _head_facts(services, registry, model_id)
    f = facts[model_id]
    return {
        "model_id": model_id,
        "catalog_hash": head,
        "snapshot_id": None if f.version.snapshot_id is None else str(f.version.snapshot_id),
        "partitions": [
            {"partition": label(p, f.grain), "files": s.files, "bytes": s.bytes, "rows": s.rows}
            for p, s in sorted(f.stats.items())
        ],
    }


# --- key indexes ---------------------------------------------------------------------------------


def _index(row: KeyIndexRow, facts: TableFacts | None) -> dict[str, Any]:
    problem = (
        "the table does not exist" if facts is None else index_problem(to_meta(row), facts.version)
    )
    return {**as_dict(row), "fresh": problem is None, "problem": problem}


@router.get("/indexes")
def indexes(services: ServicesDep) -> list[dict[str, Any]]:
    """Every index a contract needs, whether it can be trusted right now, and its history."""
    registry = services.registry()
    _, facts = _head_facts(services, registry)
    out = []
    with services.db.session() as s:
        for model_id, columns in required_indexes(registry):
            current = latest(s, model_id, columns)
            history = s.scalars(
                select(KeyIndexRow)
                .where(KeyIndexRow.model_id == model_id, KeyIndexRow.columns == list(columns))
                .order_by(KeyIndexRow.created_at.desc())
                .limit(10)
            ).all()
            snapshot = facts[model_id].version.snapshot_id
            out.append(
                {
                    "model_id": model_id,
                    "columns": list(columns),
                    "table_snapshot_id": None if snapshot is None else str(snapshot),
                    "current": _index(current, facts[model_id]) if current else None,
                    "history": [as_dict(h) for h in history],
                }
            )
    return out


@router.post("/indexes/rebuild", status_code=202)
def rebuild(
    body: IndexRebuild, services: ServicesDep, actor: Actor = "local-user"
) -> dict[str, str]:
    columns = tuple(sorted(body.columns))
    if (body.model_id, columns) not in required_indexes(services.registry()):
        raise PlanningError(
            f"No contract needs an index on {body.model_id} ({', '.join(columns)})."
        )
    with services.db.session() as s:
        job_id = enqueue(s, "build_index", {"model_id": body.model_id, "columns": list(columns)})
        audit(s, "index.rebuild_requested", actor=actor, model_id=body.model_id, job_id=job_id)
    return {"job_id": job_id}


@router.post("/indexes/lookup")
def lookup(body: IndexLookupIn, services: ServicesDep) -> dict[str, Any]:
    """Which partitions contain these keys? Refuses to answer from an index it cannot trust."""
    registry = services.registry()
    spec = registry.get(body.model_id)
    columns = tuple(sorted(body.columns))
    if any(set(k) != set(columns) for k in body.keys):
        raise PlanningError(f"Every key must give exactly these columns: {', '.join(columns)}.")
    keys = tuple(
        normalize_key([k[c] for c in columns], columns, spec.column_types) for k in body.keys
    )
    _, facts = _head_facts(services, registry, body.model_id)
    found = make_resolver(services.db, facts)(body.model_id, columns, keys)
    return {
        "usable": found.usable,
        "problem": found.problem,
        "index_id": found.index_id,
        "snapshot_id": None if found.snapshot_id is None else str(found.snapshot_id),
        "matches": [
            {
                "key": display_key(k, columns),
                "partitions": Partitions.of(found.matches[k]).model_dump(mode="json")
                if k in found.matches
                else None,
            }
            for k in keys
        ]
        if found.usable
        else [],
    }
