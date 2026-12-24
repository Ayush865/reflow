import { useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { api } from "../../api/endpoints";
import type { ChangeRequest } from "../../api/types";
import { ErrorNote, Panel } from "../../components/ui";
import { useJob } from "../../components/useJob";

const CUSTOMER = "C101";

const ORDERS_CORRECTION: ChangeRequest = {
  change_type: "SOURCE_PARTITION_CORRECTION",
  source_model: "silver.orders",
  reason: "Orders for 2026-10-10 were corrected at source.",
  changed_partitions: [{ start: "2026-10-10", end: "2026-10-10" }],
};

const LOGIC_CHANGE: ChangeRequest = {
  change_type: "TRANSFORMATION_LOGIC_CHANGE",
  source_model: "gold.daily_customer_revenue",
  reason: "Net revenue now deducts a processing fee (logic version 2).",
  target_logic_version: 2,
};

function Scenario({ title, about, children }: { title: string; about: string; children: ReactNode }) {
  return (
    <li className="border-line flex flex-wrap items-center justify-between gap-2 border-b py-2 last:border-b-0">
      <div className="min-w-0 flex-1 basis-72">
        <h3>{title}</h3>
        <p className="text-dim">{about}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">{children}</div>
    </li>
  );
}

export default function Scenarios({ demo }: { demo: boolean }) {
  const navigate = useNavigate();
  const [done, setDone] = useState<string>();
  const plan = (change: ChangeRequest) => void navigate("/changes/new", { state: { change } });
  const job = useJob((finished) => {
    const change = finished.result?.change_request;
    if (running === "stale") start("stale-correct", "correct-customer", { customer_id: CUSTOMER });
    else if (change) plan(change);
    else setDone("Done.");
  });
  const [running, setRunning] = useState("");
  const start = (name: string, operation: string, body?: Record<string, unknown>) => {
    setRunning(name);
    setDone(undefined);
    void job.start(() => api.demo(operation, body));
  };
  const button = (name: string, label: string, onClick: () => void) => (
    <button type="button" className="btn" disabled={job.busy} onClick={onClick}>
      {job.busy && running.startsWith(name) ? "Working" : label}
    </button>
  );

  return (
    <Panel title="Guided scenarios" note="Each opens a prefilled change that you review before planning.">
      <ErrorNote error={job.error} />
      <p aria-live="polite" className="text-dim text-xs">
        {job.busy ? `${job.status ?? "Queueing"}. The worker is doing real work.` : done}
      </p>
      <ul>
        {demo && (
          <Scenario
            title="A. Correct a customer"
            about={`Moves ${CUSTOMER} to another region in silver.customers, then plans from that change.`}
          >
            {button("correct", "Correct and plan", () =>
              start("correct", "correct-customer", { customer_id: CUSTOMER }),
            )}
          </Scenario>
        )}
        <Scenario
          title="B. Correct one order date"
          about="silver.orders 2026-10-10. Shows the trailing window reading more than it writes."
        >
          {button("b", "Plan it", () => plan(ORDERS_CORRECTION))}
        </Scenario>
        <Scenario
          title="C. Change transformation logic"
          about="gold.daily_customer_revenue moves to version 2 over all history."
        >
          {button("c", "Plan it", () => plan(LOGIC_CHANGE))}
        </Scenario>
        {demo && (
          <>
            <Scenario
              title="Stale key index"
              about={`Appends late orders without refreshing the key index, then corrects ${CUSTOMER}. The plan widens to every partition.`}
            >
              {button("stale", "Append orders and plan", () => start("stale", "append-orders", {}))}
            </Scenario>
            <Scenario
              title="Bad source data"
              about="Delivers an order with no customer to bronze.orders_raw. Data quality should block publication."
            >
              {button("bad", "Inject and plan", () => start("bad", "inject-bad-order", {}))}
              {button("unbad", "Remove bad order", () => start("unbad", "remove-bad-order"))}
            </Scenario>
            <Scenario
              title="Stale publish"
              about="Commits an unrelated customer to production, so a run that is ready to publish becomes stale."
            >
              {button("move", "Move production", () => start("move", "add-customer"))}
            </Scenario>
          </>
        )}
      </ul>
    </Panel>
  );
}
