import { useState } from "react";
import { Link } from "react-router";
import { api } from "../../api/endpoints";
import type { Lineage, Model } from "../../api/types";
import Dag from "../../components/Dag";
import { Empty, Facts, Loaded, Page, Panel, Table } from "../../components/ui";
import { bytes, count, grainNoun, ranges, ruleLabel, sentence } from "../../lib/format";
import { usePoll } from "../../lib/usePoll";

function Details({ model }: { model: Model }) {
  return (
    <Panel title={model.model_id} note={sentence(model.kind)}>
      <p className="mb-2">{model.description}</p>
      <Facts
        items={[
          ["Layer", model.layer],
          ["Owner", model.owner],
          [
            "Partitioning",
            model.partition_column ? `${model.partition_column} (${model.partition_type})` : "unpartitioned",
          ],
          ["Primary key", model.primary_key.join(", ")],
          [
            "Partitions",
            model.table
              ? `${count(model.table.partitions.count)} ${grainNoun(model.table.partitions.grain, model.table.partitions.count)}`
              : "unknown",
          ],
          ["Range", model.table ? ranges(model.table.partitions, 2) : "unknown"],
          ["Files", count(model.table?.files)],
          ["Size", bytes(model.table?.bytes)],
          ["Rows", count(model.table?.rows)],
          [
            "Snapshot",
            <code key="s" className="break-all">
              {model.table?.snapshot_id ?? "unknown"}
            </code>,
          ],
          ["Logic change scope", sentence(model.logic_change_scope.type)],
          [
            "Active logic version",
            model.kind === "source"
              ? "none (source)"
              : String(model.logic_timeline?.default ?? model.initial_logic_version),
          ],
        ]}
      />
      {Object.keys(model.logic_versions).length > 0 && (
        <>
          <h3 className="mt-3">Logic versions</h3>
          <ul>
            {Object.entries(model.logic_versions).map(([v, entry]) => (
              <li key={v} className="break-all">
                {v}: <code>{entry}</code>
              </li>
            ))}
          </ul>
        </>
      )}
      {model.dependencies.length > 0 && (
        <>
          <h3 className="mt-3">Contracts</h3>
          <ul className="space-y-1">
            {model.dependencies.map((d) => (
              <li key={d.contract.contract_id} className="break-words">
                From {d.model_id}: {ruleLabel(d.contract.rule)}
                <span className="text-dim block text-xs">
                  <code>{d.contract.contract_id}</code> v{d.contract.version}, effective {d.contract.effective_at}
                  {d.contract.columns_used && `, uses ${d.contract.columns_used.join(", ")}`}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="mt-3">
        <Link to={`/tables/${model.model_id}`}>Partitions of this table</Link>
      </p>
    </Panel>
  );
}

function Alternative({ lineage, onSelect }: { lineage: Lineage; onSelect: (model: string) => void }) {
  return (
    <Panel title="Models and dependencies" note="Text form of the graph">
      <Table label="Models and dependencies" head={["Model", "Layer", "Depends on"]}>
        {lineage.nodes.map((n) => (
          <tr key={n.model_id}>
            <td>
              <button
                type="button"
                className="text-accent cursor-pointer text-left underline"
                onClick={() => onSelect(n.model_id)}
              >
                {n.model_id}
              </button>
            </td>
            <td>{n.layer}</td>
            <td>
              {lineage.edges
                .filter((e) => e.downstream === n.model_id)
                .map((e) => (
                  <p key={e.upstream}>
                    {e.upstream}: {ruleLabel(e.rule)}
                  </p>
                ))}
            </td>
          </tr>
        ))}
      </Table>
    </Panel>
  );
}

export default function LineagePage() {
  const lineage = usePoll("lineage", api.lineage);
  const models = usePoll("models", api.models);
  const [selected, setSelected] = useState<string>();
  const model = models.data?.models.find((m) => m.model_id === selected);
  return (
    <Page title="Lineage">
      <Loaded state={lineage}>
        {(graph) => (
          <>
            <Dag
              lineage={graph}
              selected={selected}
              onSelect={setSelected}
              mark={(id) => {
                const node = graph.nodes.find((n) => n.model_id === id);
                const detail = `${node?.layer}, ${node?.kind}`;
                return { impacted: false, detail, label: `${id}: ${detail}` };
              }}
            />
            <div aria-live="polite">
              {!selected ? (
                <Empty>Select a model to see its contracts, logic versions and table statistics.</Empty>
              ) : (
                <Loaded state={models}>{() => (model ? <Details model={model} /> : null)}</Loaded>
              )}
            </div>
            <Alternative lineage={graph} onSelect={setSelected} />
          </>
        )}
      </Loaded>
    </Page>
  );
}
