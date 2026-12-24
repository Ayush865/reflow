"""Turn measurements into pass/fail results with stated expectations."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from reflow.certification.oracle import MAX_EXAMPLES, Comparison, PartitionDifference, uneven_rows
from reflow.domain.impact.partitions import PartitionSet, label
from reflow.registry.loader import Registry
from reflow.registry.manifest import (
    ExpressionCheck,
    ModelSpec,
    NotNullCheck,
    PartitionCompletenessCheck,
    ReferentialCheck,
    RowCountDropCheck,
    Severity,
    UniqueCheck,
)
from reflow.spark.session import partition_filter, partition_label


@dataclass(frozen=True)
class CheckResult:
    model_id: str
    check_id: str
    category: str
    passed: bool
    summary: str
    expected: str
    severity: Severity = Severity.BLOCKER
    measured: dict[str, Any] = field(default_factory=dict)


# --- certification -----------------------------------------------------------------------------


def reference_checks(comparison: Comparison, rewritten: PartitionSet) -> list[CheckResult]:
    """Split differences by whether the plan claimed the partition. The two mean different bugs."""
    inside: dict[str, PartitionDifference] = {}
    outside: dict[str, PartitionDifference] = {}
    for name, d in comparison.differences.items():
        claimed = name == "*" or date.fromisoformat(name) in rewritten
        (inside if claimed else outside)[name] = d

    def result(check_id: str, found: Mapping[str, Any], good: str, bad: str, want: str) -> Any:
        missing = sum(d.missing_rows for d in found.values())
        extra = sum(d.unexpected_rows for d in found.values())
        names = sorted(found)
        return CheckResult(
            model_id=comparison.model_id,
            check_id=check_id,
            category="certification",
            passed=not found,
            summary=good
            if not found
            else f"{bad} {', '.join(names[:MAX_EXAMPLES])}"
            + (f" and {len(names) - MAX_EXAMPLES} more" if len(names) > MAX_EXAMPLES else "")
            + f": {missing} reference row(s) missing, {extra} unexpected.",
            expected=want,
            measured={
                "partitions_compared": comparison.partitions_compared,
                "candidate_rows": comparison.candidate_rows,
                "reference_rows": comparison.reference_rows,
                "candidate_digest": comparison.candidate_digest,
                "reference_digest": comparison.reference_digest,
                "differences": [
                    {
                        "partition": d.partition,
                        "missing_rows": d.missing_rows,
                        "unexpected_rows": d.unexpected_rows,
                    }
                    for d in list(found.values())[:MAX_EXAMPLES]
                ],
            },
        )

    return [
        result(
            "rewritten_partitions_match_reference",
            inside,
            f"All {len(rewritten)} rewritten partition(s) equal the reference, row for row.",
            "Rewritten partition(s) differ from the reference:",
            "Every rewritten partition equals an independent full recomputation.",
        ),
        result(
            "no_affected_partition_was_missed",
            outside,
            "Every partition left alone already equals the reference.",
            "Partition(s) this plan did not rewrite differ from the reference:",
            "Partitions outside the plan equal the reference, so none needed rebuilding. A failure "
            "means the plan missed one, or production has an older uncorrected problem there.",
        ),
    ]


def untouched_check(
    model: ModelSpec,
    rewritten: PartitionSet,
    base_files: Mapping[str, date],
    candidate_files: Mapping[str, date],
) -> CheckResult:
    """Outside the plan, production and candidate must point at the very same data files."""
    before = {f: p for f, p in base_files.items() if p not in rewritten}
    after = {f: p for f, p in candidate_files.items() if p not in rewritten}
    changed = {before[f] for f in before.keys() - after.keys()}
    changed |= {after[f] for f in after.keys() - before.keys()}
    names = sorted(label(p, model.partition_type) for p in changed)
    untouched = len(set(before.values()))
    return CheckResult(
        model_id=model.model_id,
        check_id="untouched_partitions_unchanged",
        category="certification",
        passed=not changed,
        summary=f"{untouched} other partition(s) still use the same {len(before)} data file(s)."
        if not changed
        else f"Partition(s) outside the plan changed: {', '.join(names[:MAX_EXAMPLES])}.",
        expected="Partitions outside the plan keep exactly the data files production has.",
        measured={"untouched_partitions": untouched, "files": len(before), "changed": names[:50]},
    )


def tables_check(planned: set[str], changed: set[str]) -> CheckResult:
    extra = sorted(changed - planned)
    return CheckResult(
        model_id="*",
        check_id="only_planned_tables_changed",
        category="certification",
        passed=not extra,
        summary=f"Only planned tables changed on the candidate branch: {len(changed)}."
        if not extra
        else f"Unplanned tables changed on the candidate branch: {', '.join(extra)}.",
        expected="The catalog diff between base and candidate lists planned tables only.",
        measured={"changed": sorted(changed), "planned": sorted(planned)},
    )


# --- data quality --------------------------------------------------------------------------------


def schema_check(
    model: ModelSpec, base: Mapping[str, str], candidate: Mapping[str, str]
) -> CheckResult:
    expected = {c.name: c.type.replace("bigint", "long").replace(",", ", ") for c in model.columns}
    problems = []
    for name, kind in expected.items():
        got = candidate.get(name, "missing").replace("timestamptz", "timestamp")
        if got.replace(" ", "") != kind.replace(" ", ""):
            problems.append(f"{name} is {got}, expected {kind}")
    dropped = sorted(set(base) - set(candidate))
    problems += [f"{name} was dropped" for name in dropped]
    return CheckResult(
        model_id=model.model_id,
        check_id="schema_compatible",
        category="quality",
        passed=not problems,
        summary="; ".join(problems) or f"{len(expected)} columns match the registered schema.",
        expected="Candidate columns match the manifest and none of production's was dropped.",
        measured={"candidate": dict(candidate)},
    )


def quality_checks(
    spark: SparkSession,
    registry: Registry,
    model: ModelSpec,
    candidate_catalog: str,
    base_catalog: str,
    rewritten: PartitionSet,
) -> list[CheckResult]:
    """The manifest's checks, over the rewritten partitions of the candidate."""
    where = partition_filter(model, rewritten)
    candidate = spark.table(f"{candidate_catalog}.{model.table_identifier}").where(where)
    base = spark.table(f"{base_catalog}.{model.table_identifier}").where(where)
    out: list[CheckResult] = []
    counts: tuple[dict[str, int], dict[str, int]] | None = None
    measured: dict[str, Any]

    def partition_counts() -> tuple[dict[str, int], dict[str, int]]:
        nonlocal counts
        if counts is None:
            counts = (_counts(model, base), _counts(model, candidate))
        return counts

    for check in model.validation:
        match check:
            case NotNullCheck():
                row = candidate.agg(
                    *(F.count(F.when(F.col(c).isNull(), 1)).alias(c) for c in check.columns)
                ).first()
                assert row is not None
                nulls = {c: int(row[c]) for c in check.columns}
                bad = sum(nulls.values())
                name, want = "not_null", f"No nulls in {', '.join(check.columns)}."
                summary, measured = f"{bad} null value(s).", {"nulls": nulls}
            case UniqueCheck():
                dup = candidate.groupBy(*check.columns).count().where("count > 1")
                bad = dup.count()
                name, want = "unique", f"One row per ({', '.join(check.columns)})."
                summary, measured = f"{bad} duplicated key(s).", {"duplicated_keys": bad}
            case PartitionCompletenessCheck():
                before, present = partition_counts()
                # A day without rows in production either may simply have none.
                empty = sorted(before.keys() - present.keys())
                bad = 0 if check.allow_empty else len(empty)
                name, want = "partition_completeness", "No partition with rows became empty."
                summary = (
                    f"{len(present)} of {len(rewritten)} partitions have rows, "
                    f"{len(empty)} became empty."
                )
                measured = {"empty": empty[:50]}
            case RowCountDropCheck():
                before, after = partition_counts()
                drops = {
                    p: round(100 * (n - after.get(p, 0)) / n, 2)
                    for p, n in before.items()
                    if 100 * (n - after.get(p, 0)) / n > check.max_drop_pct
                }
                bad = len(drops)
                name = "row_count_drop"
                want = f"No partition loses more than {check.max_drop_pct:g}% of its rows."
                summary, measured = f"{bad} partition(s) dropped too far.", {"drop_pct": drops}
            case ExpressionCheck():
                # NULL is a failure: an invariant that cannot be evaluated does not hold.
                bad = candidate.where(f"NOT coalesce(({check.expression}), false)").count()
                name, want = check.name, f"Every row satisfies: {check.expression}"
                summary, measured = f"{bad} row(s) violate it.", {"violations": bad}
            case ReferentialCheck():
                target = registry.models[check.references_model]
                keys = spark.table(f"{candidate_catalog}.{target.table_identifier}")
                renamed = keys.select(
                    *(
                        F.col(r).alias(c)
                        for r, c in zip(check.references_columns, check.columns, strict=True)
                    )
                ).distinct()
                orphans = candidate.select(*check.columns).distinct()
                bad = orphans.join(renamed, check.columns, "left_anti").count()
                name = "referential"
                want = f"Every ({', '.join(check.columns)}) exists in {target.model_id}."
                summary, measured = f"{bad} unmatched key(s).", {"unmatched_keys": bad}
        out.append(
            CheckResult(
                model_id=model.model_id,
                check_id=name,
                category="quality",
                passed=bad == 0,
                summary=summary,
                expected=want,
                severity=check.severity,
                measured=measured,
            )
        )
    return out


def _counts(model: ModelSpec, frame: DataFrame) -> dict[str, int]:
    if model.partition_column is None:
        total = frame.count()
        return {"*": total} if total else {}
    return {
        partition_label(r[0]): int(r[1])
        for r in frame.groupBy(model.partition_column).count().collect()
    }


def metric_diff(
    spark: SparkSession,
    model: ModelSpec,
    candidate_catalog: str,
    base_catalog: str,
    rewritten: PartitionSet,
) -> list[tuple[str, dict[str, Any] | None, dict[str, Any] | None]]:
    """(partition, production metrics, candidate metrics) for each rewritten partition."""
    metrics = [F.count("*").alias("rows")] + [
        F.expr(m.expression).alias(m.name) for m in model.comparison_metrics
    ]
    partition: Any = F.col(model.partition_column) if model.partition_column else F.lit(None)

    def collect(catalog: str) -> dict[str, dict[str, Any]]:
        frame = spark.table(f"{catalog}.{model.table_identifier}")
        frame = frame.where(partition_filter(model, rewritten))
        rows = frame.groupBy(partition.alias("_p")).agg(*metrics).collect()
        return {
            partition_label(r["_p"]): {
                # Decimals travel as strings: JSON numbers would round them.
                k: v if v is None or isinstance(v, int) else str(v)
                for k, v in r.asDict().items()
                if k != "_p"
            }
            for r in rows
        }

    before, after = collect(base_catalog), collect(candidate_catalog)
    return [(p, before.get(p), after.get(p)) for p in sorted(before.keys() | after.keys())]


def row_changes(
    spark: SparkSession,
    model: ModelSpec,
    candidate_catalog: str,
    base_catalog: str,
    rewritten: PartitionSet,
) -> dict[str, dict[str, Any]]:
    """How many rows really differ from production in each rewritten partition.

    A rewritten partition is replaced whole, so this is usually far less than the rows written.
    An updated row counts once as removed and once as added.
    """
    columns = [c.name for c in model.columns]
    where = partition_filter(model, rewritten)
    candidate, base = (
        spark.table(f"{c}.{model.table_identifier}").where(where)
        for c in (candidate_catalog, base_catalog)
    )
    partition: Any = F.col(model.partition_column) if model.partition_column else F.lit(None)
    n, whole = F.col("_n"), F.struct(*columns)

    def example(side: Any) -> Any:
        # The smallest row of each side, so an updated row is usually shown next to itself.
        return F.to_json(F.min(F.when(side, whole)), {"ignoreNullFields": "false"})

    rows = (
        uneven_rows(candidate, base, columns)
        .groupBy(partition.alias("_p"))
        .agg(
            F.sum(F.when(n < 0, -n).otherwise(0)).alias("removed"),
            F.sum(F.when(n > 0, n).otherwise(0)).alias("added"),
            example(n < 0).alias("removed_example"),
            example(n > 0).alias("added_example"),
        )
        .collect()
    )

    def parsed(text: str | None) -> dict[str, Any] | None:
        # Decimals travel as strings: JSON numbers would round them.
        return json.loads(text, parse_float=str) if text else None

    return {
        partition_label(r["_p"]): {
            "removed": int(r["removed"]),
            "added": int(r["added"]),
            "removed_example": parsed(r["removed_example"]),
            "added_example": parsed(r["added_example"]),
        }
        for r in rows
    }
