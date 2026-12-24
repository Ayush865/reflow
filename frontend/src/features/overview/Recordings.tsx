import { Link } from "react-router";
import { api } from "../../api/endpoints";
import type { RunSummary } from "../../api/types";
import { Loaded, Panel, StateTag } from "../../components/ui";
import { usePoll } from "../../lib/usePoll";

/** The first run of each kind, in the order in which the demo is told. */
const STORIES: { title: string; about: string; is: (run: RunSummary) => boolean }[] = [
  {
    title: "A customer moves region",
    about: "One customer becomes 3 days, then 49 rolling windows and 1 month.",
    is: (r) => r.change_type === "DIMENSION_ATTRIBUTE_CORRECTION" && r.totals.rewrite_partitions === 53 && !r.fault,
  },
  {
    title: "One day of orders was wrong",
    about: "Reads 59 days to rebuild 30, because of the trailing window.",
    is: (r) => r.change_type === "SOURCE_PARTITION_CORRECTION",
  },
  {
    title: "The revenue formula changes",
    about: "All history is rebuilt, because all history is affected.",
    is: (r) => r.change_type === "TRANSFORMATION_LOGIC_CHANGE",
  },
  {
    title: "The key index is out of date",
    about: "The same kind of correction widens to every partition instead of guessing.",
    is: (r) => r.change_type === "DIMENSION_ATTRIBUTE_CORRECTION" && r.totals.rewrite_partitions === 185,
  },
  {
    title: "Sabotage: one affected day is skipped",
    about: "Certification finds the missing day and blocks publishing.",
    is: (r) => r.fault === "omit_partition",
  },
  {
    title: "Sabotage: one row is lost",
    about: "One missing row out of 83,968 is enough to block publishing.",
    is: (r) => r.fault === "drop_row",
  },
];

export default function Recordings() {
  const runs = usePoll("recorded-runs", (s) => api.runs(50, 0, undefined, s));
  return (
    <Panel title="Recorded scenarios" note="Real runs. Open one to see its checks, or its plan.">
      <Loaded state={runs}>
        {({ items }) => (
          <ul>
            {STORIES.map(({ title, about, is }) => {
              const run = items.findLast(is);
              return (
                run && (
                  <li
                    key={title}
                    className="border-line flex flex-wrap items-center justify-between gap-2 border-b py-2 last:border-b-0"
                  >
                    <div className="min-w-0 flex-1 basis-72">
                      <h3>{title}</h3>
                      <p className="text-dim">{about}</p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <StateTag state={run.state} />
                      <Link className="btn" to={`/plans/${run.plan_id}`} aria-label={`Plan: ${title}`}>
                        Plan
                      </Link>
                      <Link className="btn" to={`/runs/${run.run_id}`} aria-label={`Run: ${title}`}>
                        Run
                      </Link>
                    </div>
                  </li>
                )
              );
            })}
          </ul>
        )}
      </Loaded>
    </Panel>
  );
}
