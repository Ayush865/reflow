import { Link, useParams } from "react-router";
import { api } from "../../api/endpoints";
import { Loaded, Page, Panel, StateTag } from "../../components/ui";
import { time } from "../../lib/format";
import { RECORDED } from "../../lib/recorded";
import { usePoll } from "../../lib/usePoll";
import Approve from "./Approve";
import PlanView from "./PlanView";

export default function PlanPage() {
  const { planId = "" } = useParams();
  const plan = usePoll(
    planId,
    (signal) => api.plan(planId, signal),
    () => 15_000,
  );
  const lineage = usePoll("lineage", api.lineage);
  const system = usePoll("system", api.system);
  return (
    <Page
      title={
        <>
          Plan <code>{planId}</code>
        </>
      }
    >
      <Loaded state={plan}>
        {(data) => (
          <>
            <p className="text-dim text-xs">Created {time(data.created_at)}</p>
            <PlanView key={data.plan_id} plan={data} lineage={lineage.data} />
            {!RECORDED && <Approve plan={data} demo={system.data?.demo_mode ?? false} />}
            {data.runs.length > 0 && (
              <Panel title="Runs of this plan">
                <ul className="space-y-1">
                  {data.runs.map((run) => (
                    <li key={run.run_id} className="flex flex-wrap items-center gap-2">
                      <Link to={`/runs/${run.run_id}`}>
                        <code>{run.run_id}</code>
                      </Link>
                      <StateTag state={run.state} />
                    </li>
                  ))}
                </ul>
              </Panel>
            )}
          </>
        )}
      </Loaded>
    </Page>
  );
}
