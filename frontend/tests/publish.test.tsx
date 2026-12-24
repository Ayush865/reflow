import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Check, Run, Task } from "../src/api/types";
import PublishGate from "../src/features/runs/PublishGate";
import { actions } from "../src/features/runs/runState";
import ready from "./fixtures/run_ready.json";
import failed from "./fixtures/run_failed.json";
import tasks from "./fixtures/tasks.json";

const run = ready as unknown as Run;
const view = (value: Run, onChange = () => {}) =>
  render(
    <PublishGate
      run={value}
      tasks={tasks as unknown as Task[]}
      checks={[{ passed: true } as Check]}
      onChange={onChange}
    />,
  );
const publishButton = () => screen.getByRole("button", { name: "Publish" }) as HTMLButtonElement;

describe("publish gate", () => {
  it("is disabled when the gate is closed, with reasons", () => {
    view(failed as unknown as Run);
    expect(publishButton().disabled).toBe(true);
    expect(screen.getByText("The run is FAILED, not READY_TO_PUBLISH.")).toBeTruthy();
  });

  it("is disabled when the state is not ready even if a gate says open", () => {
    view({ ...run, state: "VALIDATING" });
    expect(publishButton().disabled).toBe(true);
  });

  it("requires acknowledging warnings, then posts the acknowledgement", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(run), { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    const onChange = vi.fn();
    view({ ...run, gate: { open: true, reasons: [], warnings_to_acknowledge: ["Row counts moved."] } }, onChange);
    fireEvent.click(publishButton());
    const confirm = screen.getAllByRole("button", { name: "Publish", hidden: true }).at(-1) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { hidden: true }));
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);
    await waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(fetch).toHaveBeenCalledWith(
      `/api/v1/runs/${run.run_id}/publish`,
      expect.objectContaining({ method: "POST", body: '{"acknowledge_warnings":true}' }),
    );
  });

  it("offers only the actions the state allows", () => {
    expect(actions(run)).toEqual({ cancel: false, retry: false, reject: true, replan: false });
    expect(actions({ ...run, production_moved: true }).replan).toBe(true);
    expect(actions(failed as unknown as Run)).toEqual({ cancel: false, retry: false, reject: false, replan: true });
    expect(actions({ ...run, state: "RUNNING" })).toEqual({ cancel: true, retry: false, reject: false, replan: false });
    expect(actions({ ...run, state: "PUBLISHED" })).toEqual({
      cancel: false,
      retry: false,
      reject: false,
      replan: false,
    });
  });
});
