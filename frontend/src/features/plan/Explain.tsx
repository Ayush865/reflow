import { api } from "../../api/endpoints";
import type { Explanation } from "../../api/types";
import { Loaded } from "../../components/ui";
import { ranges, sentence } from "../../lib/format";
import { usePoll } from "../../lib/usePoll";

export function Path({ explanation }: { explanation: Explanation }) {
  return (
    <div className="space-y-2">
      <p>{explanation.summary}</p>
      <ol className="space-y-2">
        {explanation.steps.map((step, i) => (
          <li key={i} className="border-line border-l-2 pl-3">
            <p className="font-semibold break-words">
              {i + 1}. {step.upstream} → {step.downstream}
            </p>
            <p className="text-dim text-xs">
              {sentence(step.rule_type)}, contract <code>{step.contract_id}</code> v{step.contract_version},{" "}
              {step.exact ? "exact" : "conservative"}
            </p>
            <p className="break-words">
              {ranges(step.from_partitions)} gives {step.to_partition === "*" ? "whole table" : step.to_partition}
            </p>
            <p className="text-dim break-words">{step.text}</p>
            {step.keys.length > 0 && (
              <p>
                Matched keys: <code>{step.keys.join("; ")}</code>
              </p>
            )}
            {step.index_id && (
              <p className="text-dim text-xs break-all">
                Index <code>{step.index_id}</code> at snapshot <code>{step.index_snapshot_id ?? "unknown"}</code>
              </p>
            )}
          </li>
        ))}
      </ol>
    </div>
  );
}

export default function Explain({ planId, model, partition }: { planId: string; model: string; partition: string }) {
  const state = usePoll(`${planId}/${model}/${partition}`, (signal) => api.explain(planId, model, partition, signal));
  return (
    <div aria-live="polite" className="bg-sunken mt-2 rounded p-3">
      <h3 className="mb-1 flex flex-wrap items-center gap-2">
        Impact path for {partition === "*" ? "the whole table" : partition}
        {state.data && (
          <span className="text-dim font-normal">{state.data.in_contract ? "affected" : "not affected"}</span>
        )}
      </h3>
      <Loaded state={state}>{(explanation) => <Path explanation={explanation} />}</Loaded>
    </div>
  );
}
