from pyspark.sql import DataFrame

from reflow_demo.generator import DemoOptions, customers, raw_events

SMALL = {"orders": 500, "customers": 50}


def rows(frame: DataFrame) -> list[str]:
    return sorted(map(str, frame.collect()))


def test_same_seed_gives_the_same_data_and_another_seed_does_not(stack):
    for build in (customers, raw_events):
        first, again, other = (
            rows(build(stack.spark, DemoOptions(seed=seed, **SMALL))) for seed in (42, 42, 43)
        )
        assert first == again
        assert first != other
