import { ApiError } from "./client";

interface Row {
  id?: number;
  state?: string;
  run_id?: string | null;
}

export interface Recording {
  recorded_at: string;
  answers: Record<string, unknown>;
  lists: Record<string, Row[]>;
}

let loading: Promise<Recording> | undefined;

export function recording(): Promise<Recording> {
  loading ??= import("../../recording/recording.json").then((m) => m.default as unknown as Recording);
  return loading;
}

/** Answers like the API did when `scripts/record.py` ran. Refuses everything that would change something. */
export function answer(from: Recording, path: string, method: string): unknown {
  if (method !== "GET") {
    throw new ApiError("recorded", "This is a recording, so nothing can be changed here. Run Reflow locally.", 403);
  }
  if (path in from.answers) return from.answers[path];

  const url = new URL(path, "http://recorded");
  const name = url.pathname.replace("/api/v1/", "").replace(/^runs\/(.+)\/logs$/, "logs/$1");
  const rows = from.lists[name];
  if (!rows) throw new ApiError("not_found", "This is not part of the recording.", 404);
  const number = (key: string, otherwise: number) => Number(url.searchParams.get(key) ?? otherwise);
  if (name.startsWith("logs/")) return rows.filter((r) => (r.id ?? 0) > number("after", 0));
  const matching = rows.filter((r) =>
    (["state", "run_id"] as const).every((k) => !url.searchParams.get(k) || r[k] === url.searchParams.get(k)),
  );
  const offset = number("offset", 0);
  return { total: matching.length, items: matching.slice(offset, offset + number("limit", 50)) };
}
