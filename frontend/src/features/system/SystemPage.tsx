import { useState } from "react";
import { Link } from "react-router";
import { api } from "../../api/endpoints";
import { Empty, Facts, Hash, Loaded, Page, Pager, Panel, Table, Verdict } from "../../components/ui";
import { count, sentence, time } from "../../lib/format";
import { usePoll } from "../../lib/usePoll";

const PAGE = 25;

function Audit() {
  const [offset, setOffset] = useState(0);
  const audit = usePoll(`audit/${offset}`, (s) => api.audit({ limit: PAGE, offset }, s));
  return (
    <Panel title="Audit trail" note="Newest first">
      <Loaded state={audit}>
        {({ total, items }) =>
          total === 0 ? (
            <Empty>No events.</Empty>
          ) : (
            <>
              <Table label="Audit trail" head={["At", "Event", "Actor", "Subject", "Data"]}>
                {items.map((e) => (
                  <tr key={e.id}>
                    <td className="whitespace-nowrap">{time(e.at)}</td>
                    <td>{e.event}</td>
                    <td>{e.actor}</td>
                    <td>
                      {e.run_id ? (
                        <Link to={`/runs/${e.run_id}`}>
                          <code>{e.run_id}</code>
                        </Link>
                      ) : e.plan_id ? (
                        <Link to={`/plans/${e.plan_id}`}>
                          <code>{e.plan_id}</code>
                        </Link>
                      ) : (
                        <code>{e.change_id ?? ""}</code>
                      )}
                    </td>
                    <td className="text-dim min-w-64 text-xs break-all">{JSON.stringify(e.data)}</td>
                  </tr>
                ))}
              </Table>
              <Pager offset={offset} limit={PAGE} total={total} onChange={setOffset} />
            </>
          )
        }
      </Loaded>
    </Panel>
  );
}

export default function SystemPage() {
  const system = usePoll("system", api.system, () => 5000);
  return (
    <Page title="System">
      <Loaded state={system}>
        {(info) => (
          <>
            <Panel title="Dependencies">
              <Table label="Dependency checks" head={["Check", "Result", "Detail"]}>
                {Object.entries(info.checks).map(([name, check]) => (
                  <tr key={name}>
                    <td>{name}</td>
                    <td>
                      <Verdict ok={check.ok} yes="Healthy" no="Unhealthy" />
                    </td>
                    <td className="break-words">{check.detail}</td>
                  </tr>
                ))}
              </Table>
            </Panel>
            <Panel title="Workers" note={`${count(info.queued_jobs)} queued job(s)`}>
              {info.workers.length === 0 ? (
                <Empty>No worker has reported in the last five minutes.</Empty>
              ) : (
                <Table label="Workers" head={["Worker", "Started", "Last seen", "Current job"]}>
                  {info.workers.map((w) => (
                    <tr key={w.worker_id}>
                      <td>
                        <code>{w.worker_id}</code>
                      </td>
                      <td>{time(w.started_at)}</td>
                      <td>{time(w.seen_at)}</td>
                      <td>{w.current_job ?? "idle"}</td>
                    </tr>
                  ))}
                </Table>
              )}
            </Panel>
            <Panel title="Configuration and versions">
              <Facts
                items={[
                  ["Version", info.version],
                  ["Production branch", info.production_branch],
                  ["Production commit", <Hash key="h" value={info.production_hash} />],
                  ["Demo mode", info.demo_mode ? "on" : "off"],
                  ["Warnings block publish", info.warnings_block_publish ? "yes" : "no"],
                  ["Candidate branch retention", `${info.candidate_retention_days} days`],
                  ["Key normalization version", info.key_normalization_version],
                  ...Object.entries(info.services).map(([k, v]) => [sentence(k), v] as [string, string]),
                ]}
              />
            </Panel>
            <Panel title="Resource profile" note="Inputs to every estimate">
              <Facts items={Object.entries(info.resource_profile).map(([k, v]) => [sentence(k), v ?? "not set"])} />
            </Panel>
          </>
        )}
      </Loaded>
      <Audit />
    </Page>
  );
}
