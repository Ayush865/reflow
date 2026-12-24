import { Link, useSearchParams } from "react-router";
import { api } from "../../api/endpoints";
import { RUN_STATES } from "../../api/types";
import { ConfidenceTag, Empty, Loaded, Page, Pager, Panel, StateTag, Table, Verdict } from "../../components/ui";
import { count, seconds, sentence, time } from "../../lib/format";
import { usePoll } from "../../lib/usePoll";

const PAGE = 20;

export default function RunsPage() {
  const [params, setParams] = useSearchParams();
  const state = params.get("state") ?? "";
  const runOffset = Number(params.get("runs")) || 0;
  const planOffset = Number(params.get("plans")) || 0;
  const set = (key: string, value: string | number) =>
    setParams(
      (p) => {
        if (value) p.set(key, String(value));
        else p.delete(key);
        if (key === "state") p.delete("runs");
        return p;
      },
      { replace: true },
    );
  const runs = usePoll(
    `runs/${state}/${runOffset}`,
    (s) => api.runs(PAGE, runOffset, state, s),
    () => 5000,
  );
  const plans = usePoll(`plans/${planOffset}`, (s) => api.plans(PAGE, planOffset, s));

  return (
    <Page title="Runs and plans">
      <Panel title="Runs">
        <label className="mb-2 flex items-center gap-2">
          State
          <select value={state} onChange={(e) => set("state", e.target.value)}>
            <option value="">All states</option>
            {RUN_STATES.map((s) => (
              <option key={s} value={s}>
                {sentence(s)}
              </option>
            ))}
          </select>
        </label>
        <Loaded state={runs}>
          {({ total, items }) =>
            items.length === 0 ? (
              <Empty>No runs{state ? " in this state" : " yet. Approve a plan to create one"}.</Empty>
            ) : (
              <>
                <Table label="Runs" head={["Run", "State", "Change", "Partitions rewritten", "Created"]}>
                  {items.map((r) => (
                    <tr key={r.run_id}>
                      <td>
                        <Link to={`/runs/${r.run_id}`}>
                          <code>{r.run_id}</code>
                        </Link>
                      </td>
                      <td>
                        <StateTag state={r.state} />
                        {r.fault && <span className="text-bad block text-xs">Sabotaged: {r.fault}</span>}
                      </td>
                      <td className="min-w-64">
                        {r.reason}
                        <span className="text-dim block text-xs">
                          {sentence(r.change_type)} on {r.source_model}
                        </span>
                      </td>
                      <td>{count(r.totals.rewrite_partitions)}</td>
                      <td className="whitespace-nowrap">{time(r.created_at)}</td>
                    </tr>
                  ))}
                </Table>
                <Pager offset={runOffset} limit={PAGE} total={total} onChange={(o) => set("runs", o)} />
              </>
            )
          }
        </Loaded>
      </Panel>
      <Panel title="Plans">
        <Loaded state={plans}>
          {({ total, items }) =>
            items.length === 0 ? (
              <Empty>
                No plans yet. <Link to="/changes/new">Describe a change</Link>.
              </Empty>
            ) : (
              <>
                <Table
                  label="Plans"
                  head={["Plan", "Confidence", "Change", "Rewritten", "Avoided", "Est. time", "Created"]}
                >
                  {items.map((p) => (
                    <tr key={p.plan_id}>
                      <td>
                        <Link to={`/plans/${p.plan_id}`}>
                          <code>{p.plan_id}</code>
                        </Link>
                        {p.status === "NO_IMPACT" && <Verdict ok yes="No impact" />}
                      </td>
                      <td>
                        <ConfidenceTag value={p.confidence} />
                      </td>
                      <td className="min-w-64">
                        {p.reason}
                        <span className="text-dim block text-xs">
                          {sentence(p.change_type)} on {p.source_model}
                        </span>
                      </td>
                      <td>{count(p.totals.rewrite_partitions)}</td>
                      <td>{count(p.totals.avoided_partitions)}</td>
                      <td>{seconds(p.totals.seconds)}</td>
                      <td className="whitespace-nowrap">{time(p.created_at)}</td>
                    </tr>
                  ))}
                </Table>
                <Pager offset={planOffset} limit={PAGE} total={total} onChange={(o) => set("plans", o)} />
              </>
            )
          }
        </Loaded>
      </Panel>
    </Page>
  );
}
