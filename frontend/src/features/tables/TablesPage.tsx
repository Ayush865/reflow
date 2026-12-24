import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import { api } from "../../api/endpoints";
import { Empty, Loaded, Page, Pager, Panel, Table } from "../../components/ui";
import { bytes, count } from "../../lib/format";
import { usePoll } from "../../lib/usePoll";

const PAGE = 50;

function Partitions({ modelId }: { modelId: string }) {
  const state = usePoll(modelId, (s) => api.partitions(modelId, s));
  const [offset, setOffset] = useState(0);
  return (
    <Loaded state={state}>
      {({ partitions, snapshot_id }) => (
        <Panel
          title={modelId}
          note={
            <>
              Snapshot <code className="break-all">{snapshot_id ?? "none"}</code>
            </>
          }
        >
          {partitions.length === 0 ? (
            <Empty>This table has no data.</Empty>
          ) : (
            <>
              <Table label={`Partitions of ${modelId}`} head={["Partition", "Files", "Size", "Rows"]}>
                {partitions.slice(offset, offset + PAGE).map((p) => (
                  <tr key={p.partition}>
                    <td>{p.partition === "*" ? "whole table" : p.partition}</td>
                    <td className="num">{count(p.files)}</td>
                    <td className="num">{bytes(p.bytes)}</td>
                    <td className="num">{count(p.rows)}</td>
                  </tr>
                ))}
              </Table>
              <Pager offset={offset} limit={PAGE} total={partitions.length} onChange={setOffset} />
            </>
          )}
        </Panel>
      )}
    </Loaded>
  );
}

export default function TablesPage() {
  const { modelId } = useParams();
  const navigate = useNavigate();
  const lineage = usePoll("lineage", api.lineage);
  return (
    <Page title="Tables">
      <Loaded state={lineage}>
        {({ nodes }) => (
          <label className="flex flex-wrap items-center gap-2">
            Table
            <select
              value={modelId ?? ""}
              onChange={(e) => void navigate(e.target.value ? `/tables/${e.target.value}` : "/tables")}
            >
              <option value="">Choose a table</option>
              {nodes.map((n) => (
                <option key={n.model_id}>{n.model_id}</option>
              ))}
            </select>
          </label>
        )}
      </Loaded>
      {modelId ? <Partitions key={modelId} modelId={modelId} /> : <Empty>Choose a table to see its partitions.</Empty>}
    </Page>
  );
}
