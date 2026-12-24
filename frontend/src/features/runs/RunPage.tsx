import { Link, useParams } from "react-router";
import { api } from "../../api/endpoints";
import type { Run } from "../../api/types";
import { Facts, Hash, Loaded, Notice, Page, Panel, StateTag } from "../../components/ui";
import { count, sentence, time } from "../../lib/format";
import { RECORDED } from "../../lib/recorded";
import { usePoll } from "../../lib/usePoll";
import { Logs, Tasks, Timeline } from "./Activity";
import Checks from "./Checks";
import PublishGate from "./PublishGate";
import { CertificatePanel, Diff, Measurements } from "./Results";
import RunActions from "./RunActions";
import { pollDelay } from "./runState";

function Detail({ run, reload }: { run: Run; reload: () => void }) {
  const version = `${run.run_id}/${run.state}/${JSON.stringify(run.tasks)}`;
  const tasks = usePoll(`tasks/${version}`, (s) => api.tasks(run.run_id, s));
  const checks = usePoll(`checks/${version}`, (s) => api.checks(run.run_id, s));
  return (
    <>
      {run.fault && (
        <Notice tone="bad" title="This run was sabotaged on purpose">
          Demo fault <code>{run.fault}</code>:{" "}
          {run.fault === "omit_partition"
            ? "the planner was made to leave out one affected partition."
            : "the executor was made to drop a row."}{" "}
          Certification is expected to fail and block publication.
        </Notice>
      )}
      {(run.state === "STALE" || (run.production_moved && !RECORDED)) && (
        <Notice tone="warn" title="Stale: production has moved">
          This run was built on <Hash value={run.base_hash} />; production is now <Hash value={run.production_hash} />.
          It cannot be published. Re-plan against current production.
        </Notice>
      )}
      {run.error && (
        <Notice tone="bad" title={`Run failed: ${sentence(run.error.code)}`}>
          <p className="break-words">{run.error.message}</p>
          <p className="text-dim">
            {run.error.retryable ? "The failure is transient and can be retried." : "Retrying would repeat it."}
          </p>
        </Notice>
      )}
      {run.cancel_requested && run.state !== "CANCELLED" && (
        <Notice tone="warn" title="Cancel requested">
          The run stops at the next task boundary.
        </Notice>
      )}
      {!RECORDED && <RunActions run={run} onChange={reload} />}

      <Panel title="Run" note={<StateTag state={run.state} />}>
        {run.change && <p className="mb-2">{run.change.reason}</p>}
        <Facts
          items={[
            [
              "Plan",
              <Link key="plan" to={`/plans/${run.plan_id}`}>
                <code>{run.plan_id}</code>
              </Link>,
            ],
            ["Change", run.change ? `${sentence(run.change.change_type)} on ${run.change.source_model}` : "unknown"],
            [
              "Candidate branch",
              <code key="branch" className="break-all">
                {run.branch}
              </code>,
            ],
            ["Base commit", <Hash key="base" value={run.base_hash} />],
            ["Candidate commit", <Hash key="candidate" value={run.candidate_hash} />],
            ["Published commit", <Hash key="published" value={run.published_hash} />],
            ["Production now", <Hash key="production" value={run.production_hash} />],
            ["Partitions rewritten", count(run.totals.rewrite_partitions)],
            ["Approved by", run.approved_by],
            ["Created", time(run.created_at)],
            ["Finished", run.finished_at ? time(run.finished_at) : "not finished"],
          ]}
        />
      </Panel>

      <PublishGate run={run} tasks={tasks.data ?? []} checks={checks.data ?? []} onChange={reload} />
      <Timeline run={run} />
      <Loaded state={checks}>{(list) => <Checks checks={list} />}</Loaded>
      <Loaded state={tasks}>{(list) => <Tasks tasks={list} />}</Loaded>
      <Measurements measurements={run.measurements} />
      <Diff run={run} />
      <Logs run={run} />
      <CertificatePanel run={run} />
    </>
  );
}

export default function RunPage() {
  const { runId = "" } = useParams();
  const run = usePoll(runId, (s) => api.run(runId, s), pollDelay);
  return (
    <Page
      title={
        <>
          Run <code>{runId}</code>
        </>
      }
    >
      <Loaded state={run}>{(data) => <Detail key={data.run_id} run={data} reload={run.reload} />}</Loaded>
    </Page>
  );
}
