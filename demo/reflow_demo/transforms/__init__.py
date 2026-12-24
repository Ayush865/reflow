"""Demo transforms.

Each transform is a pure function of `ctx.read(model_id)`. The same function serves two callers:

* selective recomputation, where `ctx.read` returns only the planned read set;
* the correctness oracle, where `ctx.read` returns whole tables.

A transform must not know which one is calling. It may emit rows for partitions nobody asked for;
the executor keeps only the planned ones. `ctx.horizon` is the last date the output should cover.
"""
