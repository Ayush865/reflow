"""Impact propagation: from one classified change to every partition that must be rebuilt.

Pure: every catalog fact arrives as an argument. See docs/IMPACT_SEMANTICS.md for the vocabulary.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from enum import StrEnum

from reflow.domain.changes import KEY_CHANGES, PARTITION_CHANGES, ChangeRequest, ChangeType
from reflow.domain.errors import PlanningError
from reflow.domain.impact.partitions import Grain, PartitionSet, bucket_end, bucket_start
from reflow.domain.impact.rules import (
    CalendarBucket,
    GlobalDependency,
    ImpactRule,
    KeyFilteredJoin,
    KeyFilteredJoinThenPartition,
    RollingWindow,
    RuleResult,
    SamePartition,
    affected_outputs,
    grain_problem,
    map_partitions,
    partition_step,
    required_inputs,
    widen,
)
from reflow.domain.index import IndexLookup, IndexResolver
from reflow.domain.logic import LogicTimeline
from reflow.registry.loader import Registry
from reflow.registry.manifest import (
    AllHistory,
    CustomContract,
    Dependency,
    ExplicitPartitionRange,
    FromEffectiveDate,
    ModelKind,
    ModelSpec,
)

DEFAULT_MAX_PARTITIONS = 3660
MAX_PATHS = 25
END_OF_TIME = date(9999, 1, 1)  # first day of a year, quarter and month


class PlanningMode(StrEnum):
    NORMAL = "NORMAL"
    CONSERVATIVE = "CONSERVATIVE"


class Confidence(StrEnum):
    EXACT_WITHIN_CONTRACT = "EXACT_WITHIN_CONTRACT"
    CONSERVATIVE = "CONSERVATIVE"


@dataclass(frozen=True)
class EdgeTrace:
    """One evaluated contract. Kept even when it selects nothing, so absence is explained."""

    upstream: str
    downstream: str
    contract_id: str
    contract_version: int
    rule: ImpactRule
    changed_inputs: PartitionSet
    outputs: PartitionSet
    exact: bool
    calculation: str
    warning: str | None = None
    lookup: IndexLookup | None = None


@dataclass(frozen=True)
class ReadRequirement:
    upstream: str
    partitions: PartitionSet
    calculation: str


@dataclass(frozen=True)
class ModelImpact:
    model_id: str
    is_root: bool
    recompute: bool
    known: PartitionSet
    contract: PartitionSet
    write: PartitionSet
    deferred: PartitionSet
    reads: tuple[ReadRequirement, ...]
    traces: tuple[EdgeTrace, ...]
    paths: tuple[tuple[str, ...], ...]
    paths_truncated: bool
    exact: bool
    full_refresh: bool
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class ImpactAnalysis:
    change: ChangeRequest
    mode: PlanningMode
    base_hash: str
    registry_fingerprint: str
    horizon: date
    root_scope: str
    models: tuple[ModelImpact, ...]
    unaffected: tuple[EdgeTrace, ...]
    """Contracts that were evaluated and selected nothing."""
    warnings: tuple[str, ...]
    logic: Mapping[str, LogicTimeline] = field(default_factory=dict)
    """Logic timelines as they will be once this plan is published."""

    def model(self, model_id: str) -> ModelImpact:
        return next(m for m in self.models if m.model_id == model_id)

    @property
    def confidence(self) -> Confidence:
        exact = all(m.exact for m in self.models)
        return Confidence.EXACT_WITHIN_CONTRACT if exact else Confidence.CONSERVATIVE

    @property
    def has_work(self) -> bool:
        return any(m.recompute and m.write for m in self.models)

    @property
    def lookups(self) -> tuple[IndexLookup, ...]:
        traces = [t for m in self.models for t in m.traces] + list(self.unaffected)
        return tuple(t.lookup for t in traces if t.lookup)


@dataclass(frozen=True)
class _Root:
    partitions: PartitionSet
    exact: bool
    description: str
    warning: str | None = None
    lookup: IndexLookup | None = None
    logic_scope: PartitionSet | None = None
    """Where a new logic version applies from now on. None means everywhere."""


def analyze_impact(
    change: ChangeRequest,
    registry: Registry,
    known: Mapping[str, PartitionSet],
    resolve_index: IndexResolver,
    base_hash: str,
    mode: PlanningMode = PlanningMode.NORMAL,
    max_partitions: int = DEFAULT_MAX_PARTITIONS,
) -> ImpactAnalysis:
    """`known` holds each enabled table's partitions at `base_hash`."""
    source = registry.get(change.source_model)
    change.check_against(source)
    enabled = {m for m, spec in registry.models.items() if spec.enabled}
    missing = sorted(enabled - set(known))
    if missing:
        raise PlanningError(f"No partition metadata was supplied for {', '.join(missing)}.")

    # Days in unrelated tables say nothing about which days this lineage has.
    lineage = {m: known[m] for m in enabled & registry.dag.related(source.model_id)}
    data_until = _horizon(lineage, PartitionSet(Grain.NONE))
    everything = _possible_outputs(source, known, {}, data_until)
    root = _root_scope(change, source, everything, resolve_index)
    horizon = _horizon(lineage, root.partitions)
    warnings = list(filter(None, [root.warning]))
    if change.effective_from and change.change_type in KEY_CHANGES:
        warnings.append(
            "effective_from was not used to narrow this correction: the dimension holds current "
            "values only, so the corrected attribute applies to every historical join."
        )
    created = root.partitions.difference(known[source.model_id])
    if created and source.kind is ModelKind.TRANSFORM:
        warnings.append(
            f"{source.model_id}: {created.describe()} does not exist in production yet and will "
            "be created if its inputs contain data."
        )

    impacts: dict[str, ModelImpact] = {}
    if root.partitions:
        impacts[source.model_id] = _root_impact(source, root, known)
    unaffected: list[EdgeTrace] = []
    reachable = registry.dag.descendants(source.model_id) & enabled
    for model_id in registry.dag.order:
        if model_id not in reachable:
            continue
        model = registry.models[model_id]
        traces = [
            _evaluate_edge(
                change,
                source,
                model,
                dep,
                impacts,
                _possible_outputs(model, known, impacts, horizon),
                resolve_index,
                mode,
            )
            for dep in model.dependencies
            if dep.model_id in impacts
        ]
        unaffected.extend(t for t in traces if not t.outputs)
        hits = tuple(t for t in traces if t.outputs)
        if hits:
            impacts[model_id] = _model_impact(
                model, hits, impacts, known, horizon, max_partitions, registry, source.model_id
            )

    for impact in impacts.values():
        warnings.extend(impact.warnings)
    logic = dict(registry.logic)
    if change.target_logic_version is not None:
        logic[source.model_id] = logic[source.model_id].apply(
            change.target_logic_version, root.logic_scope
        )
    return ImpactAnalysis(
        change=change,
        mode=mode,
        base_hash=base_hash,
        registry_fingerprint=registry.fingerprint,
        horizon=horizon,
        root_scope=root.description,
        models=tuple(impacts.values()),
        unaffected=tuple(unaffected),
        warnings=tuple(dict.fromkeys(warnings)),
        logic=logic,
    )


# --- root scope --------------------------------------------------------------------------------


def _root_scope(
    change: ChangeRequest, source: ModelSpec, known: PartitionSet, resolve_index: IndexResolver
) -> _Root:
    if change.change_type in PARTITION_CHANGES:
        partitions = change.partitions(source.partition_type)
        kind = (
            "Business dates" if change.change_type is ChangeType.LATE_ARRIVING_DATA else "Changed"
        )
        return _Root(partitions, True, f"{kind}: {partitions.describe()}")

    if change.change_type in KEY_CHANGES:
        if source.partition_type is Grain.NONE:
            return _Root(
                PartitionSet.whole_table(),
                True,
                f"{len(change.normalized_keys(source))} changed key(s) in an unpartitioned table",
            )
        problem = _key_change_may_move_rows(change, source)
        if problem:
            wide = widen(known, source.model_id, problem)
            return _Root(wide.partitions, False, wide.calculation, wide.warning)
        lookup = resolve_index(source.model_id, change.key_columns, change.normalized_keys(source))
        if not lookup.usable:
            wide = widen(known, source.model_id, lookup.problem or "index unusable")
            return _Root(wide.partitions, False, wide.calculation, wide.warning, lookup)
        found = _union(source.partition_type, lookup)
        return _Root(
            found, True, f"Partitions containing the changed keys: {found.describe()}", None, lookup
        )

    if change.change_type is ChangeType.SCHEMA_CHANGE:
        return _Root(known, True, f"Schema change: all history ({len(known)} partitions)")

    override = change.scope_override
    scope = override.scope if override else source.logic_change_scope
    origin = "override" if override else "declared"
    match scope:
        case AllHistory():
            return _Root(known, True, f"ALL_HISTORY ({origin}): {known.describe()}")
        case CustomContract():
            wide = widen(known, source.model_id, "CUSTOM_CONTRACT scope cannot be evaluated")
            return _Root(wide.partitions, False, wide.calculation, wide.warning)
        case FromEffectiveDate(effective_from=start):
            first = bucket_start(start, source.partition_type)
            later = PartitionSet.from_values(
                source.partition_type, [p for p in known if p >= first]
            )
            onwards = PartitionSet.from_range(
                source.partition_type, first, bucket_start(END_OF_TIME, source.partition_type)
            )
            return _Root(
                later,
                True,
                f"FROM_EFFECTIVE_DATE {start} ({origin}): {later.describe()}",
                logic_scope=onwards,
            )
        case ExplicitPartitionRange(start=start, end=end):
            chosen = PartitionSet.from_range(source.partition_type, start, end)
            return _Root(
                chosen,
                True,
                f"EXPLICIT_PARTITION_RANGE ({origin}): {chosen.describe()}",
                logic_scope=chosen,
            )


def _key_change_may_move_rows(change: ChangeRequest, source: ModelSpec) -> str | None:
    """Why the current index of `source` may not show every partition a key correction touches."""
    if source.kind is ModelKind.TRANSFORM:
        return "its index describes the output to be corrected, not where the corrected rows belong"
    column = source.partition_column
    if column in {*change.key_columns, *(change.changed_columns or ())}:
        return f"the correction may have moved rows between partitions of {column}"
    return None


def _possible_outputs(
    model: ModelSpec,
    known: Mapping[str, PartitionSet],
    impacts: Mapping[str, ModelImpact],
    horizon: date,
) -> PartitionSet:
    """Every partition this model could have, not only those it has today.

    "Everything" must include a day that is empty now and gets rows from new data or new logic.
    """
    outputs = known[model.model_id]
    if model.kind is not ModelKind.TRANSFORM or outputs.grain is Grain.NONE:
        return outputs
    for dep in model.dependencies:
        inputs = known[dep.model_id]
        if dep.model_id in impacts:
            inputs = inputs.union(impacts[dep.model_id].contract)
        rule = dep.contract.rule
        if isinstance(rule, SamePartition | RollingWindow | CalendarBucket):
            if grain_problem(rule, inputs.grain, outputs.grain) is None:
                mapped = map_partitions(rule, inputs, outputs, model.model_id).partitions
                outputs = outputs.union(mapped)
        elif inputs.grain is outputs.grain:
            outputs = outputs.union(inputs)
    return outputs.up_to(bucket_start(horizon, outputs.grain))


def _root_impact(source: ModelSpec, root: _Root, known: Mapping[str, PartitionSet]) -> ModelImpact:
    recompute = source.kind is ModelKind.TRANSFORM
    empty = PartitionSet(source.partition_type)
    return ModelImpact(
        model_id=source.model_id,
        is_root=True,
        recompute=recompute,
        known=known[source.model_id],
        contract=root.partitions,
        write=root.partitions if recompute else empty,
        deferred=empty,
        reads=read_requirements(source, root.partitions, known) if recompute else (),
        traces=(),
        paths=((source.model_id,),),
        paths_truncated=False,
        exact=root.exact,
        full_refresh=not root.exact,
        warnings=(),
    )


def _horizon(known: Mapping[str, PartitionSet], root: PartitionSet) -> date:
    """Latest business date for which any data exists, or is being corrected."""
    days = [p.last for m, p in known.items() if p and p.grain is Grain.DAY]
    if root and root.grain is not Grain.NONE:
        days.append(bucket_end(root.last, root.grain))
    if not days:
        raise PlanningError("No daily table has any partitions; seed the lakehouse first.")
    return max(days)


# --- edges -------------------------------------------------------------------------------------


def _evaluate_edge(
    change: ChangeRequest,
    source: ModelSpec,
    model: ModelSpec,
    dep: Dependency,
    impacts: Mapping[str, ModelImpact],
    outputs: PartitionSet,
    resolve_index: IndexResolver,
    mode: PlanningMode,
) -> EdgeTrace:
    """`outputs` is every partition `model` could have, for rules that select all of them."""
    contract = dep.contract
    upstream = impacts[dep.model_id]
    lookup: IndexLookup | None = None
    # Keys and columns describe a change made to stored data. A recomputed root is rebuilt from its
    # inputs, which may change more than was described, so then only its partitions count.
    leaves_root = upstream.is_root and not upstream.recompute
    used = contract.columns_used

    if (
        leaves_root
        and change.changed_columns
        and used is not None
        and not set(change.changed_columns) & set(used)
    ):
        result = RuleResult(
            PartitionSet(outputs.grain),
            True,
            f"None of the changed columns {sorted(change.changed_columns)} is used by "
            f"{model.model_id}; the contract declares {sorted(used)}.",
        )
    elif mode is PlanningMode.CONSERVATIVE:
        result = widen(outputs, model.model_id, "conservative mode was requested")
    elif (
        isinstance(contract.rule, KeyFilteredJoin | KeyFilteredJoinThenPartition)
        and leaves_root
        and change.changed_keys
    ):
        result, lookup = _resolve_keys(
            change, source, contract.rule, outputs, model.model_id, resolve_index
        )
    else:
        # A deferred upstream partition still taints its dependents, so use the contract set.
        result = affected_outputs(contract.rule, upstream.contract, outputs, model.model_id)

    return EdgeTrace(
        upstream=dep.model_id,
        downstream=model.model_id,
        contract_id=contract.contract_id,
        contract_version=contract.version,
        rule=contract.rule,
        changed_inputs=upstream.contract,
        outputs=result.partitions,
        exact=result.exact,
        calculation=result.calculation,
        warning=result.warning,
        lookup=lookup,
    )


def _union(grain: Grain, lookup: IndexLookup) -> PartitionSet:
    found = PartitionSet(grain)
    for partitions in lookup.matches.values():
        found = found.union(partitions)
    return found


def _resolve_keys(
    change: ChangeRequest,
    source: ModelSpec,
    rule: KeyFilteredJoin | KeyFilteredJoinThenPartition,
    outputs: PartitionSet,
    model_id: str,
    resolve_index: IndexResolver,
) -> tuple[RuleResult, IndexLookup | None]:
    join = rule.join
    if set(change.key_columns) != set(join.upstream_columns):
        return widen(
            outputs,
            model_id,
            f"the changed keys are on {list(change.key_columns)} but the join uses "
            f"{join.upstream_columns}",
        ), None
    # Normalized keys order their components by change.key_columns; align the fact columns to that.
    pairs = dict(zip(join.upstream_columns, join.via_columns, strict=True))
    via_columns = tuple(pairs[c] for c in change.key_columns)
    keys = change.normalized_keys(source)
    lookup = resolve_index(join.via_model, via_columns, keys)
    if not lookup.usable:
        return widen(outputs, model_id, f"{join.via_model}: {lookup.problem}"), lookup

    condition = " AND ".join(
        f"{source.model_id}.{a} = {join.via_model}.{pairs[a]}" for a in change.key_columns
    )
    grain = next(iter(lookup.matches.values())).grain if lookup.matches else Grain.DAY
    found = _union(grain, lookup)
    if not found:
        return RuleResult(
            PartitionSet(outputs.grain),
            True,
            f"Equi-join {condition}: the index at snapshot {lookup.snapshot_id} is valid and "
            f"none of the {len(keys)} changed key(s) occurs in {join.via_model}.",
        ), lookup
    step = partition_step(rule)
    assert step is not None
    mapped = map_partitions(step, found, outputs, model_id)
    absent = len(keys) - len(lookup.matches)
    prefix = (
        f"Equi-join {condition}: the index at snapshot {lookup.snapshot_id} maps "
        f"{len(lookup.matches)} changed key(s) to {found.describe()} of {join.via_model}"
        + (f" ({absent} key(s) do not occur)" if absent else "")
    )
    return replace(mapped, calculation=f"{prefix}. {mapped.calculation}"), lookup


# --- downstream models -------------------------------------------------------------------------


def read_requirements(
    model: ModelSpec, write: PartitionSet, known: Mapping[str, PartitionSet]
) -> tuple[ReadRequirement, ...]:
    out = []
    for dep in model.dependencies:
        result = required_inputs(dep.contract.rule, write, known[dep.model_id])
        out.append(ReadRequirement(dep.model_id, result.partitions, result.calculation))
    return tuple(out)


def _model_impact(
    model: ModelSpec,
    traces: tuple[EdgeTrace, ...],
    impacts: Mapping[str, ModelImpact],
    known: Mapping[str, PartitionSet],
    horizon: date,
    max_partitions: int,
    registry: Registry,
    root_id: str,
) -> ModelImpact:
    outputs = known[model.model_id]
    contract = PartitionSet(model.partition_type)
    for trace in traces:
        contract = contract.union(trace.outputs)
    last = bucket_start(horizon, model.partition_type)
    write = contract.up_to(last)
    warnings = [t.warning for t in traces if t.warning]
    exact = all(t.exact and impacts[t.upstream].exact for t in traces)
    full = any(isinstance(t.rule, GlobalDependency) or not t.exact for t in traces)

    if len(write) > max_partitions:
        warnings.append(
            f"{model.model_id}: {len(write)} partitions exceed the limit of {max_partitions}. "
            "Switched to a full refresh; nothing was truncated."
        )
        write, exact, full = write.union(outputs), False, True

    paths, truncated = _paths(registry, {*impacts, model.model_id}, root_id, model.model_id)
    return ModelImpact(
        model_id=model.model_id,
        is_root=False,
        recompute=True,
        known=outputs,
        contract=contract,
        write=write,
        deferred=contract.difference(write),
        reads=read_requirements(model, write, known),
        traces=traces,
        paths=paths,
        paths_truncated=truncated,
        exact=exact,
        full_refresh=full,
        warnings=tuple(warnings),
    )


def _paths(
    registry: Registry, impacted: set[str], root: str, target: str
) -> tuple[tuple[tuple[str, ...], ...], bool]:
    """Bounded set of root→target paths through impacted models only."""
    found: list[tuple[str, ...]] = []
    stack: list[tuple[str, ...]] = [(target,)]
    while stack:
        path = stack.pop()
        if path[0] == root:
            if len(found) == MAX_PATHS:
                return tuple(sorted(found)), True
            found.append(path)
            continue
        stack.extend((up, *path) for up in registry.dag.upstream(path[0]) if up in impacted)
    return tuple(sorted(found)), False
