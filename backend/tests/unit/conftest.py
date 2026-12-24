from datetime import date
from pathlib import Path

import pytest

from reflow.domain.impact.partitions import Grain, PartitionSet
from reflow.domain.index import IndexLookup
from reflow.domain.keys import normalize_key
from reflow.registry.loader import load_registry

REPO = Path(__file__).resolve().parents[3]
PREFIXES = ("reflow_demo.transforms.",)
DAY = Grain.DAY


@pytest.fixture(scope="session")
def registry():
    return load_registry(REPO / "config/models", PREFIXES)


@pytest.fixture
def known():
    """The documented demo range: 91 days, 3 months."""
    days = PartitionSet.from_range(DAY, "2026-09-01", "2026-11-30")
    return {
        "bronze.orders_raw": days,
        "silver.customers": PartitionSet.whole_table(),
        "silver.orders": days,
        "gold.daily_customer_revenue": days,
        "gold.customer_revenue_30d": days,
        "gold.monthly_region_revenue": PartitionSet.from_range(
            Grain.MONTH, "2026-09-01", "2026-11-01"
        ),
    }


class FakeIndex:
    """An index over (model, columns) holding {key tuple: [dates]}."""

    def __init__(self, entries, problem=None, types=("string",)):
        self.entries = {
            normalize_key(
                k, [str(i) for i in range(len(k))], dict(zip("012", types, strict=False))
            ): v
            for k, v in entries.items()
        }
        self.problem = problem
        self.calls = []

    def __call__(self, model_id, columns, keys):
        self.calls.append((model_id, columns, keys))
        if self.problem:
            return IndexLookup(model_id, columns, self.problem)
        matches = {
            k: PartitionSet.from_values(DAY, map(date.fromisoformat, self.entries[k]))
            for k in keys
            if k in self.entries
        }
        return IndexLookup(model_id, columns, None, "idx-1", 42, matches, len(matches))


@pytest.fixture
def index():
    return FakeIndex(
        {
            ("C101",): ["2026-10-01", "2026-10-05", "2026-10-20"],
            ("C102",): ["2026-10-05", "2026-11-02"],
        }
    )
