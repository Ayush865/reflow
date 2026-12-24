import { useState } from "react";
import { Link } from "react-router";
import type { Lineage, Plan, PlanDocument, PlanModel } from "../../api/types";
import Dag from "../../components/Dag";
import { ConfidenceTag, Empty, Facts, Hash, Notice, Panel, Table, Verdict } from "../../components/ui";
import { RECORDED } from "../../lib/recorded";
import { bytes, count, grainNoun, ranges, seconds, sentence } from "../../lib/format";
import Explain from "./Explain";
import PartitionStrip, { Legend } from "./PartitionStrip";
import Strategies from "./Strategies";

function Summary({ document }: { document: PlanDocument }) {
  const { change, totals } = document;
  const scope = [
    change.changed_keys
      ?.map((k) =>
        Object.entries(k)
          .map(([c, v]) => `${c}=${v}`)
          .join(", "),
      )
      .slice(0, 10)
      .join("; "),
    change.changed_partitions
      ?.map((p) => (p.start === "*" ? "whole table" : p.start === p.end ? p.start : `${p.start} to ${p.end}`))
      .join(", "),
    change.changed_columns?.length ? `columns ${change.changed_columns.join(", ")}` : undefined,
    change.target_logic_version != null ? `logic version ${change.target_logic_version}` : undefined,
  ]
    .filter(Boolean)
    .join("; ");
  return (
    <Panel title="Change" note={<ConfidenceTag value={document.confidence} />}>
      <p className="mb-2">{change.reason}</p>
      <Facts
        items={[
          ["Type", sentence(change.change_type)],
          ["Source model", change.source_model],
          ["What changed", scope || document.root_scope],
          ["Starting scope", document.root_scope],
          ["Mode", sentence(document.mode)],
          ["Data horizon", document.horizon],
          ["Base commit", <Hash key="base" value={document.base_hash} />],
          ["Models to recompute", count(totals.models)],
          ["Partitions to rebuild", count(totals.write_partitions)],
          ["Partitions rewritten", count(totals.rewrite_partitions)],
          ["Partitions read", count(totals.read_partitions)],
          ["Partitions avoided", count(totals.avoided_partitions)],
          ["Estimated bytes read", bytes(totals.bytes_read)],
          ["Estimated bytes written", bytes(totals.bytes_written)],
          ["Estimated time", seconds(totals.seconds)],
          ...(totals.cost != null
            ? [["Estimated cost", `${totals.cost} ${totals.currency ?? ""}`] as [string, string]]
            : []),
        ]}
      />
    </Panel>
  );
}

function ReadWrite({ models }: { models: PlanModel[] }) {
  const written = models.filter((m) => m.recompute);
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <Panel title="Write set" note="Complete partitions that are replaced">
        {written.length === 0 ? (
          <Empty>Nothing is written.</Empty>
        ) : (
          <Table label="Write set" head={["Model", "Must rebuild", "Rewritten by strategy", "Deferred", "Avoided"]}>
            {written.map((m) => (
              <tr key={m.model_id}>
                <td className="whitespace-nowrap">{m.model_id}</td>
                <td className="min-w-36">
                  <strong>{count(m.write.count)}</strong> {grainNoun(m.write.grain, m.write.count)}
                  <span className="text-dim block text-xs">{ranges(m.write)}</span>
                </td>
                <td>{m.rewrite.count === m.write.count ? "same" : `${m.rewrite.count}: ${ranges(m.rewrite)}`}</td>
                <td>{m.deferred.count ? `${m.deferred.count} past the horizon: ${ranges(m.deferred)}` : "none"}</td>
                <td>{count(m.avoided)}</td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>
      <Panel title="Read set" note="Inputs needed to rebuild the write set">
        {written.every((m) => m.reads.length === 0) ? (
          <Empty>Nothing is read.</Empty>
        ) : (
          <Table label="Read set" head={["To rebuild", "Reads from", "Partitions", "Why"]}>
            {written.flatMap((m) =>
              m.reads.map((r) => (
                <tr key={`${m.model_id}<${r.upstream}`}>
                  <td className="whitespace-nowrap">{m.model_id}</td>
                  <td className="whitespace-nowrap">{r.upstream}</td>
                  <td className="min-w-36">
                    <strong>{count(r.partitions.count)}</strong> {grainNoun(r.partitions.grain, r.partitions.count)}
                    <span className="text-dim block text-xs">{ranges(r.partitions)}</span>
                  </td>
                  <td className="text-dim text-xs">{r.calculation}</td>
                </tr>
              )),
            )}
          </Table>
        )}
      </Panel>
    </div>
  );
}

function KeyIndex({ document }: { document: PlanDocument }) {
  if (!document.indexes.length) return null;
  return (
    <Panel title="Key index lookup" note="Which fact partitions contain the changed keys">
      {document.indexes.map((index) => (
        <div key={`${index.model_id}/${index.columns.join()}`} className="space-y-2">
          <p className="flex flex-wrap items-center gap-2">
            <strong className="break-all">
              {index.model_id} ({index.columns.join(", ")})
            </strong>
            <Verdict ok={index.used} yes="Fresh, used" no="Not used" />
          </p>
          {index.problem && <p className="text-warn">Why unused: {index.problem}</p>}
          <p className="text-dim text-xs break-all">
            Index <code>{index.index_id ?? "none"}</code>, snapshot <code>{index.snapshot_id ?? "unknown"}</code>
            {index.used &&
              `. ${count(index.keys_found)} of ${count(index.keys_requested)} keys found, ${count(index.matched_fact_rows)} fact rows.`}
          </p>
          {index.used && (
            <Table label="Key matches" head={["Key", "Partitions", "Matching partitions"]}>
              {index.matches.map((m) => (
                <tr key={m.key}>
                  <td>
                    <code>{m.key}</code>
                  </td>
                  <td>{count(m.partitions.count)}</td>
                  <td>{ranges(m.partitions, 12)}</td>
                </tr>
              ))}
              {index.keys_found === 0 && (
                <tr>
                  <td colSpan={3}>
                    No changed key occurs in this table, so no partition is affected through this join.
                  </td>
                </tr>
              )}
            </Table>
          )}
          {index.matches_truncated && (
            <p className="text-dim text-xs">Only the first {index.matches.length} keys are listed.</p>
          )}
        </div>
      ))}
    </Panel>
  );
}

export default function PlanView({
  plan,
  lineage,
}: {
  plan: Pick<Plan, "plan_id" | "document" | "stale" | "stale_reasons">;
  lineage?: Lineage;
}) {
  const { document } = plan;
  const [picked, setPicked] = useState<{ model: string; partition: string }>();
  const [focused, setFocused] = useState<string>();
  const byId = new Map(document.models.map((m) => [m.model_id, m]));
  const impactedEdges = new Set(
    document.models.flatMap((m) => m.traces.filter((t) => t.outputs.count).map((t) => `${t.upstream}>${t.downstream}`)),
  );
  const impacted = document.models.filter((m) => m.contract.count > 0);
  const traceWarnings = document.models.flatMap((m) => m.traces.flatMap((t) => (t.warning ? [t.warning] : [])));
  const warnings = [...new Set([...document.warnings, ...traceWarnings])];

  const focusModel = (model: string) => {
    setFocused(model);
    window.document.getElementById(`strip-${model}`)?.scrollIntoView?.({ block: "nearest" });
  };

  return (
    <div className="space-y-4">
      {plan.stale && !RECORDED && (
        <Notice tone="warn" title="Stale plan">
          {plan.stale_reasons.join(" ")} It cannot be run.{" "}
          <Link to="/changes/new" state={{ change: document.change }}>
            Plan this change again
          </Link>
        </Notice>
      )}
      {document.status === "NO_IMPACT" && (
        <Notice tone="good" title="No impact">
          No partition needs to be rebuilt.
        </Notice>
      )}
      {document.confidence === "CONSERVATIVE" && (
        <Notice tone="warn" title="Conservative plan">
          At least one dependency could not be narrowed, so it was widened to every known partition. See the warnings
          and the key index.
        </Notice>
      )}
      {warnings.length > 0 && (
        <Notice tone="warn" title={`Warnings (${warnings.length})`}>
          <ul className="list-disc pl-5">
            {warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </Notice>
      )}
      <Summary document={document} />

      {lineage && (
        <Panel title="Impact graph" note="Highlighted models are affected. Select one to find its partitions.">
          <Dag
            lineage={lineage}
            impactedEdges={impactedEdges}
            selected={focused}
            onSelect={focusModel}
            mark={(id) => {
              const m = byId.get(id);
              const hit = !!m && m.contract.count > 0;
              const detail = !hit
                ? "not affected"
                : m.recompute
                  ? `${m.rewrite.count} of ${m.known.count} ${grainNoun(m.known.grain, m.known.count)} rewritten`
                  : "changed source";
              return { impacted: hit, detail, label: `${id}: ${detail}` };
            }}
          />
        </Panel>
      )}

      <Panel title="Partitions" note="Select a partition to see why it is or is not affected.">
        <Legend />
        <div className="mt-3 space-y-4">
          {impacted.map((model) => (
            <div
              key={model.model_id}
              id={`strip-${model.model_id}`}
              className={focused === model.model_id ? "outline-accent outline-2 outline-offset-4" : undefined}
            >
              <h3 className="break-all">{model.model_id}</h3>
              <PartitionStrip
                model={model}
                document={document}
                selected={picked?.model === model.model_id ? picked.partition : undefined}
                onSelect={(partition) => setPicked({ model: model.model_id, partition })}
              />
              {picked?.model === model.model_id && (
                <Explain planId={plan.plan_id} model={picked.model} partition={picked.partition} />
              )}
            </div>
          ))}
          {impacted.length === 0 && <Empty>No model is affected.</Empty>}
        </div>
      </Panel>

      <ReadWrite models={document.models} />
      <KeyIndex document={document} />

      {document.unaffected.length > 0 && (
        <Panel title="Dependencies with no impact">
          <ul className="space-y-1">
            {document.unaffected.map((t) => (
              <li key={`${t.upstream}>${t.downstream}`} className="break-words">
                {t.upstream} → {t.downstream}: <span className="text-dim">{t.calculation}</span>
              </li>
            ))}
          </ul>
        </Panel>
      )}

      {document.models.some((m) => m.estimates.length) && (
        <Panel title="Strategy comparison" note="All figures are estimates made before running.">
          <div className="space-y-4">
            {document.models
              .filter((m) => m.estimates.length)
              .map((m) => (
                <Strategies key={m.model_id} model={m} />
              ))}
          </div>
        </Panel>
      )}
    </div>
  );
}
