"""Correctness certificate: one stable, self-contained record of what a run did and proved."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from reflow.domain.fingerprint import fingerprint
from reflow.persistence.models import (
    AuditRow,
    CertificateRow,
    MeasurementRow,
    PlanRow,
    RunRow,
    TaskRow,
    ValidationRow,
    now,
)

SCHEMA_VERSION = 1


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


def issue_certificate(s: Session, run: RunRow) -> CertificateRow:
    """Create or replace the certificate from recorded facts. Nothing here is computed anew."""
    s.flush()
    plan = s.get_one(PlanRow, run.plan_id)
    doc = run.document
    tasks = s.scalars(select(TaskRow).where(TaskRow.run_id == run.run_id).order_by(TaskRow.seq))
    checks = list(
        s.scalars(
            select(ValidationRow)
            .where(ValidationRow.run_id == run.run_id)
            .order_by(ValidationRow.id)
        )
    )
    measured = s.scalars(select(MeasurementRow).where(MeasurementRow.run_id == run.run_id))
    events = s.scalars(select(AuditRow).where(AuditRow.run_id == run.run_id).order_by(AuditRow.id))
    certification = [c for c in checks if c.category == "certification"]
    body: dict[str, Any] = {
        "schema": "reflow.correctness-certificate",
        "schema_version": SCHEMA_VERSION,
        "run_id": run.run_id,
        "outcome": run.state,
        "certified": bool(certification)
        and all(c.passed for c in checks if c.severity == "BLOCKER"),
        "injected_fault": run.fault,
        "change": {"change_id": plan.change_id, **doc["change"]},
        "plan": {
            "plan_id": plan.plan_id,
            "fingerprint": plan.plan_fingerprint,
            "registry_fingerprint": plan.registry_fingerprint,
            "confidence": plan.confidence,
            "mode": plan.mode,
            "root_scope": doc["root_scope"],
            "horizon": doc["horizon"],
            "warnings": doc["warnings"],
        },
        "catalog": {
            "base_hash": run.base_hash,
            "candidate_branch": run.branch,
            "candidate_hash": run.candidate_hash,
            "published_hash": run.published_hash,
            "published_at": _iso(run.published_at),
        },
        "input_snapshots": doc["snapshots"],
        "models": [
            {
                "model_id": m["model_id"],
                "strategy": m["strategy"],
                "rationale": m["rationale"],
                "write_set": m["write"],
                "rewritten": m["rewrite"],
                "deferred": m["deferred"],
                "read_set": [
                    {"model_id": r["upstream"], "partitions": r["partitions"]} for r in m["reads"]
                ],
                "contracts": [
                    {
                        "contract_id": t["contract_id"],
                        "version": t["contract_version"],
                        "rule": t["rule"]["type"],
                        "exact": t["exact"],
                    }
                    for t in m["traces"]
                ],
            }
            for m in doc["models"]
        ],
        "key_indexes": [
            {k: i[k] for k in ("model_id", "columns", "used", "problem", "index_id", "snapshot_id")}
            for i in doc["indexes"]
        ],
        "logic": doc["logic"],
        "tasks": [
            {
                "task_id": t.task_id,
                "model_id": t.model_id,
                "partitions": t.partitions,
                "state": t.state,
                "attempts": t.attempt,
                "commit_hash": t.commit_hash,
                "input_snapshots": t.input_snapshots,
                "metrics": t.metrics,
            }
            for t in tasks
        ],
        "measurements": [
            {
                "model_id": m.model_id,
                "strategy": m.strategy,
                "estimated_seconds": m.estimated_seconds,
                "actual_seconds": m.actual_seconds,
                "estimated_bytes_read": m.estimated_bytes_read,
                "actual_bytes_read": m.actual_bytes_read,
                "estimated_bytes_written": m.estimated_bytes_written,
                "actual_bytes_written": m.actual_bytes_written,
                "rows_written": m.rows_written,
            }
            for m in measured
        ],
        "reference_method": (
            "Every transform downstream of the change was recomputed over its whole input at the "
            "base hash, without the plan or any key index, and compared with the candidate row by "
            "row across every partition. Nulls compare equal and duplicate rows are counted."
        ),
        "checks": [
            {
                "model_id": c.model_id,
                "check_id": c.check_id,
                "category": c.category,
                "severity": c.severity,
                "passed": c.passed,
                "summary": c.summary,
                "measured": c.measured,
                "expected": c.expected,
            }
            for c in checks
        ],
        "history": [{"at": _iso(e.at), "event": e.event, "actor": e.actor} for e in events],
    }
    digest = fingerprint(body)
    row = s.get(CertificateRow, run.run_id)
    if row is None:
        row = CertificateRow(run_id=run.run_id, schema_version=SCHEMA_VERSION)
        s.add(row)
    row.body, row.content_hash, row.issued_at = body, digest, now()
    return row


def _ranges(p: dict[str, Any]) -> str:
    spans = ", ".join(a if a == b else f"{a} → {b}" for a, b in p["ranges"])
    return f"{p['count']}: {spans}" if spans else "0"


def _cell(value: Any) -> str:
    return "unknown" if value is None else str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(body: dict[str, Any], content_hash: str) -> str:
    c, p, cat = body["change"], body["plan"], body["catalog"]
    verdict = "CERTIFIED" if body["certified"] else "NOT CERTIFIED"
    out = [
        f"# Correctness certificate: {verdict}",
        "",
        f"- Run: `{body['run_id']}` ({body['outcome']})",
        f"- Content hash (SHA-256): `{content_hash}`",
        f"- Change: `{c['change_id']}` {c['change_type']} on `{c['source_model']}`",
        f"- Reason: {_cell(c['reason'])}",
        f"- Plan: `{p['plan_id']}`, {p['confidence']}, fingerprint `{p['fingerprint']}`",
        f"- Base hash: `{cat['base_hash']}`",
        f"- Candidate hash: `{cat['candidate_hash']}` on `{cat['candidate_branch']}`",
        f"- Published hash: `{cat['published_hash'] or 'not published'}`",
    ]
    if body["injected_fault"]:
        out.append(f"- **Injected fault: `{body['injected_fault']}`. This run was sabotaged.**")
    if p["warnings"]:
        out += ["", "## Warnings", "", *(f"- {w}" for w in p["warnings"])]
    out += ["", "## Partitions", "", "| Model | Strategy | Write set | Rewritten | Read set |"]
    out.append("|---|---|---|---|---|")
    for m in body["models"]:
        reads = "<br>".join(f"{r['model_id']} {_ranges(r['partitions'])}" for r in m["read_set"])
        out.append(
            f"| `{m['model_id']}` | {m['strategy'] or 'source, not recomputed'} | "
            f"{_ranges(m['write_set'])} | {_ranges(m['rewritten'])} | {reads or '–'} |"
        )
    out += ["", "## Key indexes", ""]
    out += [
        f"- `{i['model_id']}` ({', '.join(i['columns'])}): "
        + (f"used, snapshot `{i['snapshot_id']}`" if i["used"] else f"not used, {i['problem']}")
        for i in body["key_indexes"]
    ] or ["None was needed."]
    out += ["", "## Estimate against actual", ""]
    out += ["| Model | Seconds | Bytes read | Bytes written |", "|---|---|---|---|"]
    for x in body["measurements"]:
        pairs = [
            f"{_cell(x['estimated_' + k])} est. / {_cell(x['actual_' + k])} actual"
            for k in ("seconds", "bytes_read", "bytes_written")
        ]
        out.append(f"| `{x['model_id']}` | " + " | ".join(pairs) + " |")
    out += ["", "## Reference", "", body["reference_method"], "", "## Checks", ""]
    out += ["| Result | Severity | Model | Check | Finding |", "|---|---|---|---|---|"]
    for k in body["checks"]:
        out.append(
            f"| {'pass' if k['passed'] else '**FAIL**'} | {k['severity']} | `{k['model_id']}` | "
            f"{k['check_id']} | {_cell(k['summary'])} |"
        )
    return "\n".join(out) + "\n"
