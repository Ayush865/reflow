import type { PlanModel } from "../../api/types";
import { Table, Verdict } from "../../components/ui";
import { bytes, count, seconds, sentence } from "../../lib/format";

export default function Strategies({ model }: { model: PlanModel }) {
  return (
    <div>
      <h3 className="break-words">{model.model_id}</h3>
      <p className="mb-1">{model.rationale}</p>
      <Table
        label={`Estimated strategies for ${model.model_id}`}
        head={[
          "Strategy",
          "Est. bytes read",
          "Est. bytes written",
          "Files read / written",
          "Partitions",
          "Tasks",
          "Est. time",
          "Valid",
          "Provenance",
          "Confidence",
          "Notes",
        ]}
      >
        {model.estimates.map((e) => {
          const chosen = e.strategy === model.strategy;
          return (
            <tr key={e.strategy} className={chosen ? "bg-sunken" : undefined}>
              <th scope="row" className="!text-ink min-w-40">
                {sentence(e.strategy)}
                {chosen && <span className="text-accent block">◆ Selected</span>}
              </th>
              <td className="whitespace-nowrap">{bytes(e.read?.bytes)}</td>
              <td className="whitespace-nowrap">{bytes(e.written?.bytes)}</td>
              <td className="whitespace-nowrap">
                {count(e.read?.files)} / {count(e.written?.files)}
              </td>
              <td>{count(e.write.count)}</td>
              <td>{count(e.tasks)}</td>
              <td className="whitespace-nowrap">{seconds(e.seconds)}</td>
              <td>
                <Verdict ok={e.valid} yes="Valid" no="Invalid" />
                {e.invalid_reason && <p className="min-w-40">{e.invalid_reason}</p>}
              </td>
              <td className="text-xs whitespace-nowrap">
                size: {e.size_provenance}
                <br />
                time: {e.duration_provenance}
              </td>
              <td>{e.confidence}</td>
              <td className="text-dim min-w-64 text-xs">{e.notes.join(" ")}</td>
            </tr>
          );
        })}
      </Table>
    </div>
  );
}
