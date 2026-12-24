"""The guided scenarios through the public HTTP API only, against the running stack.

Tests run in order and share one lakehouse, like a person following the walkthrough.
"""

import os
import subprocess
import time

import httpx
import pytest

API = os.environ.get("REFLOW_E2E_API")
pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not API, reason="set REFLOW_E2E_API; see scripts/test-stack.sh"),
]
DAILY = "gold.daily_customer_revenue"
ROLLING = "gold.customer_revenue_30d"
MONTHLY = "gold.monthly_region_revenue"
WAITING = {"QUEUED", "RUNNING", "VALIDATING"}


def request(method, path, expect=None, **kw):
    r = httpx.request(method, f"{API}/api/v1{path}", timeout=60, **kw)
    if expect:
        assert r.status_code == expect, r.text
    else:
        r.raise_for_status()
    return r.json()


def poll(read, done, limit=240):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        value = read()
        if done(value):
            return value
        time.sleep(0.5)
    raise AssertionError(f"timed out; last value: {value}")


def job(path, body=None):
    job_id = request("POST", path, json=body or {})["job_id"]
    result = poll(
        lambda: request("GET", f"/jobs/{job_id}"), lambda j: j["state"] in ("SUCCEEDED", "FAILED")
    )
    assert result["state"] == "SUCCEEDED", result["error"]
    return result["result"]


def plan(change):
    change_id = request("POST", "/changes", expect=201, json=change)["change_id"]
    return request("POST", "/plans", expect=201, json={"change_id": change_id})


def run(plan_id, **kw):
    started = request("POST", "/runs", expect=202, json={"plan_id": plan_id, **kw})
    return finished(started["run_id"])


def finished(run_id):
    return poll(lambda: request("GET", f"/runs/{run_id}"), lambda r: r["state"] not in WAITING)


def publish(run_id, **kw):
    body = {"acknowledge_warnings": True}
    return request("POST", f"/runs/{run_id}/publish", json=body, **kw)


def head():
    return request("GET", "/system/info")["production_hash"]


def writes(plan_):
    models = plan_["document"]["models"]
    return {m["model_id"]: m["write"]["count"] for m in models if m["recompute"]}


def failed_checks(run_id):
    return {
        (v["model_id"], v["check_id"])
        for v in request("GET", f"/runs/{run_id}/validations")
        if not v["passed"]
    }


@pytest.fixture(scope="module", autouse=True)
def seed():
    return job("/demo/seed", {"reset": True, "orders": 5000, "customers": 300})


def test_a_customer_correction_is_narrow_certified_and_published(seed):
    change = job("/demo/correct-customer", {"region": "Bengaluru"})["change_request"]
    before = head()
    p = plan(change)
    assert head() == before, "planning must not write"
    assert p["document"]["confidence"] == "EXACT_WITHIN_CONTRACT"
    assert writes(p) == {DAILY: 3, ROLLING: 49, MONTHLY: 1}
    daily = next(m for m in p["document"]["models"] if m["model_id"] == DAILY)
    assert daily["write"]["ranges"] == [[d, d] for d in seed["customer_dates"]]

    offered = {e["strategy"] for m in p["document"]["models"] for e in m["estimates"]}
    assert len(offered) == 3, "selective, range and full are compared"

    why = request(
        "GET",
        f"/plans/{p['plan_id']}/explain",
        params={"model_id": ROLLING, "partition": "2026-11-18"},
    )
    assert why["selected"]
    assert why["steps"][0]["keys"] == ["customer_id=C101"]
    assert why["steps"][1]["from_partitions"]["ranges"] == [["2026-10-20", "2026-10-20"]]

    r = run(p["plan_id"])
    assert r["state"] == "READY_TO_PUBLISH", r["error"]
    assert head() == before, "execution must not touch production"
    assert r["gate"]["open"]
    done = publish(r["run_id"])
    assert done["state"] == "PUBLISHED"
    assert head() == r["candidate_hash"]
    assert publish(r["run_id"])["state"] == "PUBLISHED", "a repeated click is harmless"

    certificate = request("GET", f"/runs/{r['run_id']}/certificate")["body"]
    assert certificate["certified"]
    assert certificate["catalog"]["published_hash"] == head()
    markdown = httpx.get(
        f"{API}/api/v1/runs/{r['run_id']}/certificate",
        params={"format": "markdown", "download": True},
    )
    assert "attachment" in markdown.headers["content-disposition"]
    assert markdown.text.startswith("# Correctness certificate: CERTIFIED")


def test_b_partition_correction_separates_reads_from_writes():
    day = {"start": "2026-10-10", "end": "2026-10-10"}
    p = plan(
        {
            "change_type": "SOURCE_PARTITION_CORRECTION",
            "source_model": "silver.orders",
            "reason": "Refunds were ignored.",
            "changed_partitions": [day],
        }
    )
    assert writes(p) == {"silver.orders": 1, DAILY: 1, ROLLING: 30, MONTHLY: 1}
    rolling = next(m for m in p["document"]["models"] if m["model_id"] == ROLLING)
    assert rolling["write"]["ranges"] == [["2026-10-10", "2026-11-08"]]
    assert rolling["reads"][0]["partitions"]["ranges"] == [["2026-09-11", "2026-11-08"]]
    r = run(p["plan_id"])
    assert r["state"] == "READY_TO_PUBLISH", r["error"]
    diff = request("GET", f"/runs/{r['run_id']}/diff", params={"model_id": "silver.orders"})
    assert diff[0]["before"]["refunded"] == "0.00"
    assert float(diff[0]["after"]["refunded"]) > 0
    publish(r["run_id"])


def test_c_logic_change_rebuilds_all_history():
    p = plan(
        {
            "change_type": "TRANSFORMATION_LOGIC_CHANGE",
            "source_model": DAILY,
            "reason": "Subtract the processing fee.",
            "target_logic_version": 2,
        }
    )
    assert writes(p) == {DAILY: 91, ROLLING: 91, MONTHLY: 3}
    r = run(p["plan_id"])
    assert r["state"] == "READY_TO_PUBLISH", r["error"]
    publish(r["run_id"])
    assert request("GET", f"/models/{DAILY}")["logic_timeline"]["default"] == 2


@pytest.mark.parametrize("fault", ["omit_partition", "drop_row"])
def test_sabotaged_run_is_caught_and_blocked(fault):
    region = "Mumbai" if fault == "omit_partition" else "Delhi"
    change = job("/demo/correct-customer", {"region": region})["change_request"]
    p, before = plan(change), head()
    r = run(p["plan_id"], fault=fault)
    assert r["state"] == "FAILED"
    assert any(c.startswith(("no_affected", "rewritten")) for _, c in failed_checks(r["run_id"]))
    assert publish(r["run_id"], expect=409)["error"]["code"] == "publish_gate_failed"
    assert head() == before


def test_stale_plan_cannot_be_published_and_can_be_replanned():
    change = job("/demo/correct-customer", {"region": "Chennai"})["change_request"]
    r = run(plan(change)["plan_id"])
    assert r["state"] == "READY_TO_PUBLISH", r["error"]
    job("/demo/add-customer")
    assert request("GET", f"/runs/{r['run_id']}")["production_moved"]
    before = head()
    assert publish(r["run_id"], expect=409)["error"]["code"] == "stale_main_head"
    assert head() == before
    again = request("POST", f"/runs/{r['run_id']}/replan", expect=201)
    assert again["base_hash"] == before
    r = run(again["plan_id"])
    assert publish(r["run_id"])["state"] == "PUBLISHED"


def test_killed_worker_is_replaced_and_the_run_still_certifies():
    """SIGKILL, not a polite stop: the lease has to expire and the job be reclaimed."""
    change = job("/demo/correct-customer", {"region": "Kolkata"})["change_request"]
    started = request("POST", "/runs", expect=202, json={"plan_id": plan(change)["plan_id"]})
    run_id = started["run_id"]
    poll(
        lambda: request("GET", f"/runs/{run_id}/tasks"),
        lambda ts: ts[0]["state"] == "SUCCEEDED",
    )
    project = os.environ.get("COMPOSE_PROJECT_NAME", "reflow")
    subprocess.run(["docker", "kill", f"{project}-worker-1"], check=True, capture_output=True)
    subprocess.run(["docker", "start", f"{project}-worker-1"], check=True, capture_output=True)
    r = finished(run_id)
    assert r["state"] == "READY_TO_PUBLISH", r["error"]
    tasks = request("GET", f"/runs/{run_id}/tasks")
    assert tasks[0]["attempt"] == 1, "a finished task is not repeated"
    publish(run_id)


def test_stale_index_is_conservative_until_rebuilt():
    job("/demo/append-orders")
    change = job("/demo/correct-customer", {"region": "Bengaluru"})["change_request"]
    wide = plan(change)
    assert wide["document"]["confidence"] == "CONSERVATIVE"
    assert writes(wide) == {DAILY: 91, ROLLING: 91, MONTHLY: 3}
    assert "stale" in wide["document"]["warnings"][0]
    job("/indexes/rebuild", {"model_id": "silver.orders", "columns": ["customer_id"]})
    narrow = plan(change)
    assert writes(narrow) == {DAILY: 3, ROLLING: 49, MONTHLY: 1}

    # The late orders were never propagated, so the narrow plan alone cannot certify.
    r = run(narrow["plan_id"])
    assert (DAILY, "no_affected_partition_was_missed") in failed_checks(r["run_id"])
    # The conservative plan covers both.
    r = run(wide["plan_id"])
    assert r["state"] == "READY_TO_PUBLISH", r["error"]
    assert r["gate"]["warnings_to_acknowledge"]
    refused = request("POST", f"/runs/{r['run_id']}/publish", expect=409, json={})
    assert "acknowledged" in refused["error"]["message"]
    publish(r["run_id"])


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"change_type": "SOURCE_PARTITION_CORRECTION"}, "changed_partitions"),
        ({"change_type": "BUSINESS_KEY_CORRECTION"}, "changed_keys"),
        ({"change_type": "TRANSFORMATION_LOGIC_CHANGE"}, "target_logic_version"),
        ({"change_type": "NONSENSE"}, "change_type"),
    ],
)
def test_incomplete_changes_are_refused_with_the_missing_field(change, message):
    body = {"source_model": "silver.orders", "reason": "testing", **change}
    error = request("POST", "/changes", expect=422, json=body)["error"]
    assert message in error["message"]
