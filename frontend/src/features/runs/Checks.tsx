import type { Check } from "../../api/types";
import { Empty, Panel, Table, Verdict } from "../../components/ui";
import { sentence } from "../../lib/format";

const rank = (c: Check) => (c.passed ? 2 : c.severity === "BLOCKER" ? 0 : 1);

function Group({ title, note, checks }: { title: string; note: string; checks: Check[] }) {
  const failed = checks.filter((c) => !c.passed).length;
  return (
    <Panel title={title} note={checks.length ? `${checks.length - failed} passed, ${failed} failed` : note}>
      {checks.length === 0 ? (
        <Empty>No results yet.</Empty>
      ) : (
        <>
          <p className="text-dim mb-1 text-xs">{note}</p>
          <Table label={title} head={["Result", "Check", "Model", "Detail"]}>
            {[...checks]
              .sort((a, b) => rank(a) - rank(b))
              .map((c) => (
                <tr key={c.id}>
                  <td>
                    <Verdict ok={c.passed} />
                    {!c.passed && <span className="text-dim block text-xs">{sentence(c.severity)}</span>}
                  </td>
                  <td>{sentence(c.check_id)}</td>
                  <td>{c.model_id === "*" ? "all" : c.model_id}</td>
                  <td className="min-w-64">
                    <p className="break-words">{c.summary}</p>
                    <details>
                      <summary className="text-dim cursor-pointer text-xs">Expected and measured</summary>
                      <p className="text-xs">{c.expected}</p>
                      <pre className="max-h-48 overflow-auto text-xs whitespace-pre-wrap break-all">
                        {JSON.stringify(c.measured, null, 2)}
                      </pre>
                    </details>
                  </td>
                </tr>
              ))}
          </Table>
        </>
      )}
    </Panel>
  );
}

export default function Checks({ checks }: { checks: Check[] }) {
  return (
    <>
      <Group
        title="Certification"
        note="The candidate is compared with an independent full recomputation."
        checks={checks.filter((c) => c.category === "certification")}
      />
      <Group
        title="Data quality"
        note="Declared validation rules on the candidate tables."
        checks={checks.filter((c) => c.category !== "certification")}
      />
    </>
  );
}
