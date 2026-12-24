"""Command line client. It uses only the public HTTP API, exactly like the web UI."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer

app = typer.Typer(no_args_is_help=True, help="Plan, run, certify and publish selective backfills.")
demo = typer.Typer(no_args_is_help=True, help="Seed data and simulate upstream changes.")
index = typer.Typer(no_args_is_help=True, help="Inspect and rebuild key-to-partition indexes.")
app.add_typer(demo, name="demo")
app.add_typer(index, name="index")

FINISHED = {"READY_TO_PUBLISH", "PUBLISHED", "FAILED", "CANCELLED", "STALE", "REJECTED"}
Json = dict[str, Any]


def call(method: str, path: str, body: Json | None = None, **params: Any) -> Any:
    base = os.environ.get("REFLOW_API_URL", "http://localhost:8400")
    headers = {"X-Reflow-User": os.environ.get("REFLOW_USER", "cli")}
    try:
        r = httpx.request(
            method, f"{base}/api/v1{path}", json=body, params=params, headers=headers, timeout=60
        )
    except httpx.TransportError as exc:
        typer.secho(f"Cannot reach the API at {base}: {exc}", fg="red", err=True)
        raise typer.Exit(2) from exc
    if r.is_error:
        try:
            payload = r.json()
        except ValueError:
            payload = {}
        error = payload.get("error")
        message = f"{error['code']}: {error['message']}" if error else r.text
        typer.secho(message, fg="red", err=True)
        raise typer.Exit(1)
    return r.json() if "json" in r.headers.get("content-type", "") else r.text


def show(data: Any) -> None:
    typer.echo(json.dumps(data, indent=2))


def ranges(p: Json) -> str:
    spans = ", ".join(a if a == b else f"{a} → {b}" for a, b in p["ranges"])
    return f"{p['count']:>3}  {spans}"


def wait_job(job_id: str) -> Json:
    while True:
        job = call("GET", f"/jobs/{job_id}")
        if job["state"] == "SUCCEEDED":
            return dict(job["result"] or {})
        if job["state"] == "FAILED":
            typer.secho(job["error"]["message"], fg="red", err=True)
            raise typer.Exit(1)
        time.sleep(1)


def print_plan(plan: Json) -> None:
    d = plan["document"]
    typer.secho(f"Plan {plan['plan_id']}  {d['status']}  {d['confidence']}", bold=True)
    typer.echo(f"  Base hash {d['base_hash'][:12]}   Scope: {d['root_scope']}")
    for w in d["warnings"]:
        typer.secho(f"  ! {w}", fg="yellow")
    for i in d["indexes"]:
        state = f"{i['matched_fact_rows']} rows match" if i["used"] else f"not used, {i['problem']}"
        typer.echo(f"  Key index {i['model_id']} ({', '.join(i['columns'])}): {state}")
    for m in d["models"]:
        typer.secho(f"\n  {m['model_id']}", bold=True)
        if not m["recompute"]:
            typer.echo(f"    changed {ranges(m['contract'])}  (source, not recomputed)")
            continue
        typer.echo(f"    must rebuild {ranges(m['write'])}")
        typer.echo(f"    will rewrite {ranges(m['rewrite'])}  [{m['strategy']}]")
        for r in m["reads"]:
            typer.echo(f"    reads        {ranges(r['partitions'])}  of {r['upstream']}")
        typer.echo(f"    left alone   {m['avoided']:>3}")
    t = d["totals"]
    seconds = "unknown" if t["seconds"] is None else f"{t['seconds']}s"
    typer.echo(f"\n  Estimated duration {seconds}")


def print_run(run: Json) -> None:
    color = {"FAILED": "red", "STALE": "yellow", "READY_TO_PUBLISH": "green", "PUBLISHED": "green"}
    typer.secho(f"Run {run['run_id']}  {run['state']}", bold=True, fg=color.get(run["state"]))
    if run["error"]:
        typer.secho(f"  {run['error']['message']}", fg="red")
    if run["gate"]:
        typer.echo(f"  Publish gate: {'open' if run['gate']['open'] else 'closed'}")
        for reason in run["gate"]["reasons"]:
            typer.echo(f"    - {reason}")


@app.command()
def health() -> None:
    """Check every dependency. Exits 1 if any is down."""
    info = call("GET", "/system/info")
    for name, check in info["checks"].items():
        typer.secho(
            f"{'ok  ' if check['ok'] else 'DOWN'}  {name:<9} {check['detail']}",
            fg="green" if check["ok"] else "red",
        )
    if not all(c["ok"] for c in info["checks"].values()):
        raise typer.Exit(1)


@app.command()
def models() -> None:
    """List models and what production holds."""
    for m in call("GET", "/models")["models"]:
        t = m["table"]
        size = f"{t['partitions']['count']:>4} partitions {t['rows']:>9} rows" if t else "no data"
        typer.echo(f"{m['model_id']:<32} {m['kind']:<10} {size}")


@app.command()
def change(
    file: Annotated[Path, typer.Argument(help="JSON change request, or - for stdin")],
) -> None:
    """Submit a change request."""
    text = sys.stdin.read() if str(file) == "-" else file.read_text()
    show(call("POST", "/changes", json.loads(text)))


@app.command()
def plan(change_id: str, conservative: bool = False, as_json: bool = False) -> None:
    """Compute and store the impact plan for a change request."""
    mode = "CONSERVATIVE" if conservative else "NORMAL"
    result = call("POST", "/plans", {"change_id": change_id, "mode": mode})
    if as_json:
        show(result)
    else:
        print_plan(result)


@app.command()
def explain(plan_id: str, model_id: str, partition: str) -> None:
    """Explain why one output partition is, or is not, in a plan."""
    e = call("GET", f"/plans/{plan_id}/explain", model_id=model_id, partition=partition)
    typer.echo(e["summary"])
    for i, s in enumerate(e["steps"], 1):
        keys = f" via keys {', '.join(s['keys'])}" if s["keys"] else ""
        typer.echo(
            f"{i}. {s['upstream']} → {s['downstream']} {s['to_partition']}{keys}\n"
            f"   {s['contract_id']} v{s['contract_version']} {s['rule_type']}: {s['text']}"
        )


@app.command()
def run(plan_id: str, fault: str | None = None, wait: bool = True) -> None:
    """Approve a plan and execute it on an isolated branch. Does not publish."""
    started = call("POST", "/runs", {"plan_id": plan_id, "fault": fault})
    if wait:
        follow(started["run_id"])
    else:
        print_run(started)


@app.command()
def follow(run_id: str) -> None:
    """Stream a run's log until it needs you. Exits 1 if it did not become publishable."""
    seen = 0
    while True:
        state = call("GET", f"/runs/{run_id}")
        for line in call("GET", f"/runs/{run_id}/logs", after=seen):
            seen = line["id"]
            typer.echo(f"  {line['at'][11:19]} {line['message']}")
        if state["state"] in FINISHED:
            print_run(state)
            if state["state"] not in ("READY_TO_PUBLISH", "PUBLISHED"):
                raise typer.Exit(1)
            return
        time.sleep(1)


@app.command()
def checks(run_id: str) -> None:
    """Show certification and quality checks."""
    for v in call("GET", f"/runs/{run_id}/validations"):
        typer.secho(
            f"{'pass' if v['passed'] else 'FAIL'}  {v['severity']:<8} {v['model_id']:<30} "
            f"{v['check_id']}: {v['summary']}",
            fg="green" if v["passed"] else "red",
        )


@app.command()
def publish(run_id: str, acknowledge_warnings: bool = False) -> None:
    """Move production to a certified run. Refused if anything changed since."""
    print_run(
        call(
            "POST",
            f"/runs/{run_id}/publish",
            {"acknowledge_warnings": acknowledge_warnings},
        )
    )


@app.command()
def cancel(run_id: str) -> None:
    """Stop a run at its next task boundary."""
    print_run(call("POST", f"/runs/{run_id}/cancel"))


@app.command()
def retry(run_id: str) -> None:
    """Resume a run that failed for a transient reason."""
    print_run(call("POST", f"/runs/{run_id}/retry"))


@app.command()
def reject(run_id: str, reason: str) -> None:
    """Discard a certified run without publishing it."""
    print_run(call("POST", f"/runs/{run_id}/reject", {"reason": reason}))


@app.command()
def replan(run_id: str) -> None:
    """Plan a stale or failed run's change again, against current production."""
    print_plan(call("POST", f"/runs/{run_id}/replan"))


@app.command()
def certificate(run_id: str, markdown: bool = True) -> None:
    """Print the correctness certificate."""
    result = call("GET", f"/runs/{run_id}/certificate", format="markdown" if markdown else "json")
    typer.echo(result) if markdown else show(result)


@index.command("list")
def index_list() -> None:
    """Show each required index and whether it can be trusted now."""
    for i in call("GET", "/indexes"):
        current = i["current"]
        state = "missing" if current is None else ("fresh" if current["fresh"] else "UNUSABLE")
        typer.echo(f"{i['model_id']} ({', '.join(i['columns'])}): {state}")
        if current and current["problem"]:
            typer.echo(f"  {current['problem']}")


@index.command("rebuild")
def index_rebuild(model_id: str, columns: list[str]) -> None:
    """Rebuild one index with a full scan."""
    job = call("POST", "/indexes/rebuild", {"model_id": model_id, "columns": columns})
    show(wait_job(job["job_id"]))


@demo.command()
def seed(reset: bool = False, orders: int = 100_000, customers: int = 5_000) -> None:
    """Create deterministic demo data. --reset drops the existing demo tables first."""
    body = {"reset": reset, "orders": orders, "customers": customers}
    show(wait_job(call("POST", "/demo/seed", body)["job_id"]))


@demo.command("correct-customer")
def correct_customer(customer_id: str = "C101", region: str | None = None) -> None:
    """Upstream moves a customer to another region."""
    body = {"customer_id": customer_id, "region": region}
    show(wait_job(call("POST", "/demo/correct-customer", body)["job_id"]))


@demo.command("append-orders")
def append_orders(count: int = 3) -> None:
    """Late orders arrive, which makes the key index stale."""
    show(wait_job(call("POST", "/demo/append-orders", {"count": count})["job_id"]))


@demo.command("add-customer")
def add_customer() -> None:
    """Commit something unrelated to production, which makes open plans stale."""
    show(wait_job(call("POST", "/demo/add-customer")["job_id"]))


@demo.command("inject-bad-order")
def inject_bad_order() -> None:
    """Deliver a source event without a customer."""
    show(wait_job(call("POST", "/demo/inject-bad-order", {})["job_id"]))


@demo.command("remove-bad-order")
def remove_bad_order() -> None:
    """Undo inject-bad-order."""
    show(wait_job(call("POST", "/demo/remove-bad-order")["job_id"]))


if __name__ == "__main__":
    app()
