"""The serialized plan: what the API returns, the worker executes and the certificate embeds."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from reflow.domain.changes import ChangeRequest
from reflow.domain.estimation.facts import PartitionStats, Provenance, TableFacts
from reflow.domain.estimation.optimizer import (
    ResourceProfile,
    Strategy,
    StrategyDecision,
    StrategyEstimate,
)
from reflow.domain.fingerprint import fingerprint
from reflow.domain.impact.partitions import Grain, PartitionSet, label, parse_partition
from reflow.domain.impact.rules import ImpactRule, partition_step, required_inputs
from reflow.domain.index import IndexLookup
from reflow.domain.keys import display_key
from reflow.domain.planning.planner import (
    Confidence,
    EdgeTrace,
    ImpactAnalysis,
    PlanningMode,
    ReadRequirement,
)
from reflow.registry.loader import Registry

MAX_KEYS_SHOWN = 20


class _Doc(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Partitions(_Doc):
    grain: Grain
    count: int
    ranges: list[tuple[str, str]]

    @classmethod
    def of(cls, p: PartitionSet) -> Partitions:
        return cls(grain=p.grain, count=len(p), ranges=p.to_pairs())

    def to_set(self) -> PartitionSet:
        return PartitionSet.from_pairs(self.grain, self.ranges)


class KeyMatch(_Doc):
    key: str
    partitions: Partitions


class IndexUse(_Doc):
    model_id: str
    columns: list[str]
    used: bool
    problem: str | None
    index_id: str | None
    snapshot_id: str | None
    keys_requested: int
    keys_found: int
    matched_fact_rows: int
    matches: list[KeyMatch]
    matches_truncated: bool


class Trace(_Doc):
    upstream: str
    downstream: str
    contract_id: str
    contract_version: int
    rule: ImpactRule
    changed_inputs: Partitions
    outputs: Partitions
    exact: bool
    calculation: str
    warning: str | None
    index: IndexUse | None


class Read(_Doc):
    upstream: str
    partitions: Partitions
    calculation: str


class Size(_Doc):
    files: int
    bytes: int
    rows: int


class Estimate(_Doc):
    strategy: Strategy
    valid: bool
    invalid_reason: str | None
    write: Partitions
    tasks: int
    read: Size | None
    written: Size | None
    seconds: float | None
    unscaled_seconds: float | None
    size_provenance: Provenance
    duration_provenance: Provenance
    confidence: Literal["high", "medium", "low"]
    notes: list[str]


class PlanModel(_Doc):
    model_id: str
    layer: str
    partition_column: str | None
    is_root: bool
    recompute: bool
    exact: bool
    full_refresh: bool
    known: Partitions
    contract: Partitions
    write: Partitions
    deferred: Partitions
    rewrite: Partitions
    """What the selected strategy will actually replace. Always covers `write`."""
    tasks: list[Partitions]
    reads: list[Read]
    avoided: int
    """Existing partitions this plan leaves alone."""
    traces: list[Trace]
    paths: list[list[str]]
    paths_truncated: bool
    strategy: Strategy | None
    rationale: str | None
    estimates: list[Estimate]


class PlanTotals(_Doc):
    models: int
    write_partitions: int
    rewrite_partitions: int
    read_partitions: int
    avoided_partitions: int
    bytes_read: int | None
    bytes_written: int | None
    seconds: float | None
    cost: float | None
    currency: str | None


class PlanDocument(_Doc):
    schema_version: Literal[1] = 1
    status: Literal["READY", "NO_IMPACT"]
    confidence: Confidence
    mode: PlanningMode
    change: ChangeRequest
    root_scope: str
    base_hash: str
    horizon: date
    registry_fingerprint: str
    plan_fingerprint: str = ""
    snapshots: dict[str, str | None]
    models: list[PlanModel]
    unaffected: list[Trace]
    indexes: list[IndexUse]
    warnings: list[str]
    logic: dict[str, dict[str, Any]]
    profile: ResourceProfile
    totals: PlanTotals

    def model(self, model_id: str) -> PlanModel | None:
        return next((m for m in self.models if m.model_id == model_id), None)


def _index(lookup: IndexLookup | None, requested: int) -> IndexUse | None:
    if lookup is None:
        return None
    shown = sorted(lookup.matches.items())[:MAX_KEYS_SHOWN]
    return IndexUse(
        model_id=lookup.model_id,
        columns=list(lookup.columns),
        used=lookup.usable,
        problem=lookup.problem,
        index_id=lookup.index_id,
        # Snapshot IDs exceed 2^53, so JavaScript would round them as numbers.
        snapshot_id=None if lookup.snapshot_id is None else str(lookup.snapshot_id),
        keys_requested=requested,
        keys_found=len(lookup.matches),
        matched_fact_rows=lookup.matched_rows,
        matches=[
            KeyMatch(key=display_key(k, lookup.columns), partitions=Partitions.of(p))
            for k, p in shown
        ],
        matches_truncated=len(lookup.matches) > MAX_KEYS_SHOWN,
    )


def _trace(t: EdgeTrace, keys: int) -> Trace:
    return Trace(
        upstream=t.upstream,
        downstream=t.downstream,
        contract_id=t.contract_id,
        contract_version=t.contract_version,
        rule=t.rule,
        changed_inputs=Partitions.of(t.changed_inputs),
        outputs=Partitions.of(t.outputs),
        exact=t.exact,
        calculation=t.calculation,
        warning=t.warning,
        index=_index(t.lookup, keys),
    )


def _read(r: ReadRequirement) -> Read:
    return Read(
        upstream=r.upstream, partitions=Partitions.of(r.partitions), calculation=r.calculation
    )


def _size(s: PartitionStats | None) -> Size | None:
    return None if s is None else Size(files=s.files, bytes=s.bytes, rows=s.rows)


RUNS_FOR_HIGH_CONFIDENCE = 3


def _confidence(e: StrategyEstimate) -> Literal["high", "medium", "low"]:
    if e.seconds is None or any("new partition" in n for n in e.notes):
        return "low"
    return "high" if e.measured_runs >= RUNS_FOR_HIGH_CONFIDENCE else "medium"


def _estimate(e: StrategyEstimate) -> Estimate:
    return Estimate(
        strategy=e.strategy,
        valid=e.valid,
        invalid_reason=e.invalid_reason,
        write=Partitions.of(e.write),
        tasks=len(e.tasks),
        read=_size(e.read),
        written=_size(e.written),
        seconds=e.seconds,
        unscaled_seconds=e.unscaled_seconds,
        size_provenance=e.size_provenance,
        duration_provenance=e.duration_provenance,
        confidence=_confidence(e),
        notes=list(e.notes),
    )


def build_document(
    analysis: ImpactAnalysis,
    decisions: dict[str, StrategyDecision],
    registry: Registry,
    facts: dict[str, TableFacts],
    profile: ResourceProfile,
) -> PlanDocument:
    source = registry.get(analysis.change.source_model)
    keys = len(analysis.change.normalized_keys(source)) if analysis.change.changed_keys else 0
    models = []
    for m in analysis.models:
        spec, decision = registry.models[m.model_id], decisions.get(m.model_id)
        chosen = decision.chosen if decision else None
        rewrite = chosen.write if chosen else m.write
        models.append(
            PlanModel(
                model_id=m.model_id,
                layer=spec.layer,
                partition_column=spec.partition_column,
                is_root=m.is_root,
                recompute=m.recompute,
                exact=m.exact,
                full_refresh=m.full_refresh,
                known=Partitions.of(m.known),
                contract=Partitions.of(m.contract),
                write=Partitions.of(m.write),
                deferred=Partitions.of(m.deferred),
                rewrite=Partitions.of(rewrite),
                tasks=[Partitions.of(t) for t in chosen.tasks] if chosen else [],
                reads=[_read(r) for r in (chosen.reads if chosen else m.reads)],
                avoided=len(m.known.difference(rewrite)) if m.recompute else 0,
                traces=[_trace(t, keys) for t in m.traces],
                paths=[list(p) for p in m.paths],
                paths_truncated=m.paths_truncated,
                strategy=decision.selected if decision else None,
                rationale=decision.rationale if decision else None,
                estimates=[_estimate(e) for e in decision.estimates] if decision else [],
            )
        )
    lookups = {(x.model_id, x.columns): x for x in analysis.lookups}
    document = PlanDocument(
        status="READY" if decisions else "NO_IMPACT",
        confidence=analysis.confidence,
        mode=analysis.mode,
        change=analysis.change,
        root_scope=analysis.root_scope,
        base_hash=analysis.base_hash,
        horizon=analysis.horizon,
        registry_fingerprint=analysis.registry_fingerprint,
        snapshots={
            m: None if f.version.snapshot_id is None else str(f.version.snapshot_id)
            for m, f in sorted(facts.items())
        },
        models=models,
        unaffected=[_trace(t, keys) for t in analysis.unaffected],
        indexes=[u for x in lookups.values() if (u := _index(x, keys))],
        warnings=list(analysis.warnings),
        logic={m: t.to_json() for m, t in sorted(analysis.logic.items())},
        profile=profile,
        totals=_totals(models, decisions, profile),
    )
    body = document.model_dump(mode="json", exclude={"plan_fingerprint"})
    return document.model_copy(update={"plan_fingerprint": fingerprint(body)})


def _totals(
    models: list[PlanModel], decisions: dict[str, StrategyDecision], profile: ResourceProfile
) -> PlanTotals:
    work = [m for m in models if m.recompute]
    chosen = [d.chosen for d in decisions.values()]
    known = bool(chosen) and all(e.seconds is not None for e in chosen)
    seconds = round(sum(e.seconds or 0 for e in chosen), 1) if known else None
    rate = profile.hourly_rate
    return PlanTotals(
        models=len(work),
        write_partitions=sum(m.write.count for m in work),
        rewrite_partitions=sum(m.rewrite.count for m in work),
        read_partitions=sum(r.partitions.count for m in work for r in m.reads),
        avoided_partitions=sum(m.avoided for m in work),
        bytes_read=sum(e.read.bytes for e in chosen if e.read) if chosen else None,
        bytes_written=sum(e.written.bytes for e in chosen if e.written) if known else None,
        seconds=seconds,
        cost=round(seconds / 3600 * rate, 4) if rate and seconds is not None else None,
        currency=profile.currency if rate else None,
    )


# --- explanations --------------------------------------------------------------------------------


class ExplanationStep(_Doc):
    upstream: str
    downstream: str
    contract_id: str
    contract_version: int
    rule_type: str
    exact: bool
    from_partitions: Partitions
    to_partition: str
    index_id: str | None = None
    index_snapshot_id: str | None = None
    keys: list[str] = []
    text: str


class Explanation(_Doc):
    model_id: str
    partition: str
    selected: bool
    in_contract: bool
    summary: str
    steps: list[ExplanationStep]


def explain(document: PlanDocument, model_id: str, partition: str) -> Explanation:
    """Walk contracts backwards from one output partition to the change request."""
    model = document.model(model_id)
    if model is None:
        return Explanation(
            model_id=model_id,
            partition=partition,
            selected=False,
            in_contract=False,
            summary=f"{model_id} is not affected by this change.",
            steps=[],
        )
    grain = model.known.grain
    value = parse_partition(partition, grain)
    name = label(value, grain)
    wanted = PartitionSet.from_values(grain, [value])
    selected = value in model.rewrite.to_set()
    in_contract = value in model.contract.to_set()
    if not in_contract:
        summary = (
            f"{name} is not affected, but the {model.strategy} strategy rewrites it because one "
            "wider rewrite is estimated to be cheaper."
            if selected
            else f"{name} is not affected: no contract maps the change to it."
        )
    elif value in model.deferred.to_set():
        summary = f"{name} is past the data horizon {document.horizon}: nothing exists there yet."
    elif model.recompute:
        summary = f"{name} may be wrong, so the complete partition is rebuilt."
    else:
        summary = f"{name} is where the change starts. This source is not recomputed."
    steps = _walk(document, model_id, wanted) if in_contract else []
    return Explanation(
        model_id=model_id,
        partition=name,
        selected=selected,
        in_contract=in_contract,
        summary=summary,
        steps=steps,
    )


def _walk(document: PlanDocument, model_id: str, wanted: PartitionSet) -> list[ExplanationStep]:
    steps: list[ExplanationStep] = []
    pending, seen = [(model_id, wanted)], set[str]()
    while pending:
        current, targets = pending.pop(0)
        model = document.model(current)
        if model is None or current in seen:
            continue
        seen.add(current)
        for t in model.traces:
            hit = targets.intersect(t.outputs.to_set())
            if not hit:
                continue
            changed = t.changed_inputs.to_set()
            keys: list[str] = []
            sources = changed
            step = partition_step(t.rule)
            if t.exact and t.index and t.index.used and step:
                facts = [
                    (m.key, m.partitions.to_set())
                    for m in t.index.matches
                    if required_inputs(step, hit, m.partitions.to_set()).partitions.intersect(
                        m.partitions.to_set()
                    )
                ]
                keys = [k for k, _ in facts]
            elif t.exact and step:
                sources = required_inputs(step, hit, changed).partitions.intersect(changed)
            steps.append(
                ExplanationStep(
                    upstream=t.upstream,
                    downstream=t.downstream,
                    contract_id=t.contract_id,
                    contract_version=t.contract_version,
                    rule_type=t.rule.type,
                    exact=t.exact,
                    from_partitions=Partitions.of(sources),
                    to_partition=hit.describe(),
                    index_id=t.index.index_id if t.index else None,
                    index_snapshot_id=t.index.snapshot_id if t.index else None,
                    keys=keys,
                    text=t.calculation,
                )
            )
            pending.append((t.upstream, sources))
    return list(reversed(steps))
