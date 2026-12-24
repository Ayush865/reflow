#!/usr/bin/env python3
"""Save what the running API answers to the UI's reads, for the read-only online version.

    python3 scripts/record.py > frontend/recording/recording.json

Nothing is written by hand: every value is an answer of the real API. Lists that the UI pages or
filters are saved whole, and frontend/src/api/recorded.ts slices them.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.environ.get("REFLOW_API", "http://127.0.0.1:8400")
V1 = "/api/v1"


def get(path):
    with urllib.request.urlopen(ROOT + path, timeout=60) as response:
        body = response.read().decode()
        return json.loads(body) if "json" in response.headers["Content-Type"] else body


def everything(path):
    items, step = [], 100
    while True:
        page = get(f"{path}{'&' if '?' in path else '?'}limit={step}&offset={len(items)}")
        items += page["items"]
        if not page["items"] or len(items) >= page["total"]:
            return items


def main():
    paths = [f"{V1}/{p}" for p in ("models", "lineage", "indexes", "system/info")]
    models = get(f"{V1}/models")["models"]
    days = {}
    for model in models:
        path = f"{V1}/tables/{model['model_id']}/partitions"
        paths.append(path)
        days[model["model_id"]] = [p["partition"] for p in get(path)["partitions"]]
    lists = {name: everything(f"{V1}/{name}") for name in ("runs", "plans", "audit")}
    for run in lists["runs"]:
        base = f"{V1}/runs/{run['run_id']}"
        paths += [base, f"{base}/tasks", f"{base}/validations", f"{base}/diff"]
        paths.append(f"{base}/certificate?format=markdown")
        lists[f"logs/{run['run_id']}"] = get(f"{base}/logs?after=0&limit=1000")
    for plan in lists["plans"]:
        base = f"{V1}/plans/{plan['plan_id']}"
        paths.append(base)
        for model in get(base)["document"]["models"]:
            for day in days[model["model_id"]]:
                query = urllib.parse.urlencode({"model_id": model["model_id"], "partition": day})
                paths.append(f"{base}/explain?{query}")
    with ThreadPoolExecutor(8) as pool:
        answers = dict(zip(paths, pool.map(get, paths), strict=True))
    recording = {"recorded_at": time.strftime("%Y-%m-%d"), "answers": answers, "lists": lists}
    json.dump(recording, sys.stdout, separators=(",", ":"), ensure_ascii=False)
    print(f"{len(answers)} answers", file=sys.stderr)


if __name__ == "__main__":
    main()
