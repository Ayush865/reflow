"""Load, cross-validate and fingerprint the model manifests."""

from __future__ import annotations

import hashlib
import importlib.util
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from reflow.domain.errors import ManifestError, NotFoundError
from reflow.domain.fingerprint import fingerprint
from reflow.domain.graph.dag import Dag
from reflow.domain.impact.partitions import Grain
from reflow.domain.impact.rules import (
    KeyFilteredJoin,
    KeyFilteredJoinThenPartition,
    grain_problem,
    partition_step,
)
from reflow.domain.keys import supported_key_type
from reflow.domain.logic import LogicTimeline
from reflow.registry.manifest import Dependency, ManifestFile, ModelSpec, ReferentialCheck

_ENTRYPOINT = re.compile(r"[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)+:[a-z_][a-z0-9_]*")


@dataclass(frozen=True)
class Registry:
    models: dict[str, ModelSpec]
    dag: Dag
    fingerprint: str
    logic: dict[str, LogicTimeline]
    """Which logic version defines each production partition, per transform model."""

    def get(self, model_id: str) -> ModelSpec:
        try:
            return self.models[model_id]
        except KeyError:
            raise NotFoundError(
                f"Model '{model_id}' is not registered.", model_id=model_id
            ) from None

    def by_table(self, table_identifier: str) -> ModelSpec:
        for model in self.models.values():
            if model.table_identifier == table_identifier:
                return model
        raise NotFoundError(f"No model owns table '{table_identifier}'.", table=table_identifier)

    def ordered(self) -> list[ModelSpec]:
        return [self.models[m] for m in self.dag.order]


def _module_source(entrypoint: str, allowed_prefixes: tuple[str, ...], model_id: str) -> Path:
    """Locate the module without importing it, so the API needs no Spark."""
    if not _ENTRYPOINT.fullmatch(entrypoint):
        raise ManifestError(
            f"{model_id}: entrypoint '{entrypoint}' must look like package.module:function.",
            model_id=model_id,
        )
    module, _, function = entrypoint.partition(":")
    if not module.startswith(allowed_prefixes):
        raise ManifestError(
            f"{model_id}: entrypoint module '{module}' is not in the allow-list "
            f"{list(allowed_prefixes)}.",
            model_id=model_id,
        )
    try:
        found = importlib.util.find_spec(module)
    except ModuleNotFoundError:
        found = None
    if found is None or not found.origin:
        raise ManifestError(
            f"{model_id}: entrypoint module '{module}' was not found.", model_id=model_id
        )
    source = Path(found.origin)
    if not re.search(rf"^def {re.escape(function)}\(", source.read_text(), re.MULTILINE):
        raise ManifestError(
            f"{model_id}: '{module}' does not define a function '{function}'.", model_id=model_id
        )
    return source


def _format(exc: ValidationError, source: str) -> str:
    lines = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
    return f"{source} is invalid: " + "; ".join(lines)


def parse_manifest(raw: Any, source: str) -> list[ModelSpec]:
    try:
        return ManifestFile.model_validate(raw).models
    except ValidationError as exc:
        raise ManifestError(_format(exc, source), source=source) from exc


def _check_edge(model: ModelSpec, dep: Dependency, models: dict[str, ModelSpec]) -> None:
    upstream, contract = models[dep.model_id], dep.contract
    where = f"{contract.contract_id} ({dep.model_id} → {model.model_id})"

    def fail(problem: str) -> None:
        raise ManifestError(f"{where}: {problem}.", model_id=model.model_id)

    unknown = set(contract.columns_used or []) - set(upstream.column_types)
    if unknown:
        fail(f"columns_used names missing columns {sorted(unknown)}")
    if model.enabled and not upstream.enabled:
        fail(f"the model is enabled but its upstream {dep.model_id} is disabled")

    step = partition_step(contract.rule)
    step_input = upstream
    if isinstance(contract.rule, KeyFilteredJoin | KeyFilteredJoinThenPartition):
        join = contract.rule.join
        # The fact's own edge must carry changes to fact partitions; the index only covers the rest.
        if join.via_model not in {d.model_id for d in model.dependencies}:
            fail(f"via_model '{join.via_model}' must also be a dependency of {model.model_id}")
        if join.via_model == dep.model_id:
            fail("a model cannot be joined to itself through a key index")
        step_input = models[join.via_model]
        for owner, columns in ((upstream, join.upstream_columns), (step_input, join.via_columns)):
            for column in columns:
                kind = owner.column_types.get(column)
                if kind is None:
                    fail(f"join column '{column}' does not exist in {owner.model_id}")
                elif not supported_key_type(kind):
                    fail(f"join column '{column}' has type {kind}, unsupported as a key")
        for a, b in zip(join.upstream_columns, join.via_columns, strict=True):
            if upstream.column_types[a] != step_input.column_types[b]:
                fail(f"join columns '{a}' and '{b}' have different types")
        if contract.columns_used is not None and not (
            set(join.upstream_columns) <= set(contract.columns_used)
        ):
            fail("columns_used must include the join columns")
        if step_input.partition_type is Grain.NONE:
            fail(f"via_model '{join.via_model}' is unpartitioned, so a key index cannot narrow it")
    if step is not None:
        problem = grain_problem(step, step_input.partition_type, model.partition_type)
        if problem:
            fail(problem)


def build_registry(
    specs: list[ModelSpec],
    allowed_prefixes: tuple[str, ...],
    logic: Mapping[str, LogicTimeline] | None = None,
) -> Registry:
    models: dict[str, ModelSpec] = {}
    tables: dict[str, str] = {}
    for spec in specs:
        if spec.model_id in models:
            raise ManifestError(f"Duplicate model_id '{spec.model_id}'.", model_id=spec.model_id)
        if spec.output_table in tables:
            raise ManifestError(
                f"{spec.model_id} and {tables[spec.output_table]} both write {spec.output_table}.",
                model_id=spec.model_id,
            )
        models[spec.model_id] = spec
        tables[spec.output_table] = spec.model_id

    dag = Dag({m.model_id: [d.model_id for d in m.dependencies] for m in models.values()})

    contract_ids: dict[str, str] = {}
    code_hashes: dict[str, dict[str, str]] = {}
    active: dict[str, LogicTimeline] = {}
    for model in models.values():
        for dep in model.dependencies:
            other = contract_ids.setdefault(dep.contract.contract_id, model.model_id)
            if (
                other != model.model_id
                or sum(
                    d.contract.contract_id == dep.contract.contract_id for d in model.dependencies
                )
                > 1
            ):
                raise ManifestError(f"Duplicate contract_id '{dep.contract.contract_id}'.")
            _check_edge(model, dep, models)
        for check in model.validation:
            if isinstance(check, ReferentialCheck):
                target = models.get(check.references_model)
                known = {c.name for c in target.columns} if target else set()
                if not set(check.references_columns) <= known:
                    raise ManifestError(
                        f"{model.model_id}: referential check points at missing "
                        f"{check.references_model}.{check.references_columns}.",
                        model_id=model.model_id,
                    )
        if model.logic_versions:
            code_hashes[model.model_id] = {
                str(version): hashlib.sha256(
                    _module_source(entry, allowed_prefixes, model.model_id).read_bytes()
                ).hexdigest()
                for version, entry in sorted(model.logic_versions.items())
            }
            timeline = (logic or {}).get(model.model_id, LogicTimeline(model.initial_logic_version))
            used = {timeline.default, *(v for v, _ in timeline.overrides)}
            if not used <= set(model.logic_versions):
                raise ManifestError(
                    f"{model.model_id}: logic versions {sorted(used)} define production, but the "
                    f"manifest declares only {sorted(model.logic_versions)}.",
                    model_id=model.model_id,
                )
            active[model.model_id] = timeline

    # Transform source is part of the fingerprint: editing code invalidates existing plans.
    digest = fingerprint(
        {
            "models": {k: models[k].model_dump(mode="json") for k in sorted(models)},
            "code": code_hashes,
            "logic": {m: t.to_json() for m, t in active.items()},
        }
    )
    return Registry(models, dag, digest, active)


def load_registry(
    directory: Path,
    allowed_prefixes: tuple[str, ...],
    logic: Mapping[str, LogicTimeline] | None = None,
) -> Registry:
    files = sorted(directory.glob("*.y*ml"))
    if not files:
        raise ManifestError(f"No model manifests found in {directory}.")
    specs: list[ModelSpec] = []
    for file in files:
        try:
            raw = yaml.safe_load(file.read_text())
        except yaml.YAMLError as exc:
            raise ManifestError(f"{file.name} is not valid YAML: {exc}", source=file.name) from exc
        specs.extend(parse_manifest(raw, file.name))
    return build_registry(specs, allowed_prefixes, logic)
