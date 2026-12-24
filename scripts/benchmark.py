#!/usr/bin/env python3
"""Measure the same change rebuilt selectively and in full, and check both against the reference.

Uses the running stack and only its public API. Nothing is published: every run is rejected after
it is measured. Needs seeded data and no other activity. Prints Markdown.

    python3 scripts/benchmark.py [repeats]
"""

import json
import os
import platform
import statistics
import sys
import time
import urllib.request

API = os.environ.get("REFLOW_API", "http://127.0.0.1:8400") + "/api/v1"
REPEATS = int(sys.argv[1]) if len(sys.argv) > 1 else 3


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        API + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def wait(path, busy):
    while (value := call("GET", path))["state"] in busy:
        time.sleep(0.5)
    return value


def measure(change_id, mode):
    plan = call("POST", "/plans", {"change_id": change_id, "mode": mode})
    run = call("POST", "/runs", {"plan_id": plan["plan_id"]})
    run = wait(f"/runs/{run['run_id']}", {"QUEUED", "RUNNING", "VALIDATING"})
    if run["state"] != "READY_TO_PUBLISH":
        sys.exit(f"{run['run_id']} ended {run['state']}: {run['error']}")
    diff = call("GET", f"/runs/{run['run_id']}/diff")
    call("POST", f"/runs/{run['run_id']}/reject", {"reason": "benchmark"})
    m = run["measurements"]
    return {
        "partitions": run["totals"]["rewrite_partitions"],
        "seconds": sum(x["actual_seconds"] for x in m),
        "estimated": sum(x["estimated_seconds"] for x in m),
        "read": sum(x["actual_bytes_read"] for x in m),
        "written": sum(x["actual_bytes_written"] for x in m),
        "rows": sum(x["rows_written"] for x in m),
        "changed": sum(d["rows_changed"]["added"] for d in diff),
    }


def correct_customer():
    job = call("POST", "/demo/correct-customer", {})["job_id"]
    return wait(f"/jobs/{job}", {"QUEUED", "RUNNING"})["result"]["change_request"]


def main():
    # The customer is corrected second: until that is propagated, certification of any other
    # change would rightly report the customer's old region.
    changes = {
        "Orders of 2026-10-10 corrected": lambda: {
            "change_type": "SOURCE_PARTITION_CORRECTION",
            "source_model": "silver.orders",
            "reason": "Benchmark",
            "changed_partitions": [{"start": "2026-10-10", "end": "2026-10-10"}],
        },
        "Customer C101 changes region": correct_customer,
    }
    info = call("GET", "/system/info")
    print(f"Measured {time.strftime('%Y-%m-%d')} on {platform.machine()} {platform.system()}, "
          f"median of {REPEATS} run(s) each, resource profile '{info['resource_profile']['name']}'.\n")
    head = ["Change", "Mode", "Partitions", "Rows changed", "Rows written", "MB read"]
    head += ["MB written", "Seconds", "Estimated seconds"]
    print("|", " | ".join(head), "|")
    print("|" + "---|" * len(head))
    for name, change in changes.items():
        change_id = call("POST", "/changes", change())["change_id"]
        # Alternate the modes so that a slow or a warm phase does not favour one of them.
        samples = {"NORMAL": [], "CONSERVATIVE": []}
        for _ in range(REPEATS):
            for mode, found in samples.items():
                found.append(measure(change_id, mode))
        for mode, found in samples.items():
            mid = {k: statistics.median(s[k] for s in found) for k in found[0]}
            spread = f"{min(s['seconds'] for s in found):.1f} to {max(s['seconds'] for s in found):.1f}"
            cells = [name, "selective" if mode == "NORMAL" else "full", f"{mid['partitions']:g}"]
            cells += [f"{mid['changed']:,.0f}", f"{mid['rows']:,.0f}"]
            cells += [f"{mid['read'] / 1e6:.2f}", f"{mid['written'] / 1e6:.2f}"]
            cells += [f"{mid['seconds']:.1f} ({spread})", f"{mid['estimated']:.1f}"]
            print("|", " | ".join(cells), "|", flush=True)


if __name__ == "__main__":
    main()
