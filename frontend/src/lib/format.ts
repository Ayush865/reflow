import type { Grain, ImpactRule, Partitions } from "../api/types";

const UNKNOWN = "unknown";
const integer = new Intl.NumberFormat("en-US");

export const count = (n: number | null | undefined) => (n == null ? UNKNOWN : integer.format(n));

export function bytes(n: number | null | undefined): string {
  if (n == null) return UNKNOWN;
  if (n < 1000) return `${n} B`;
  const units = ["kB", "MB", "GB", "TB"];
  let value = n / 1000;
  let unit = 0;
  while (value >= 999.95 && unit < units.length - 1) {
    value /= 1000;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 2 : 1)} ${units[unit]}`;
}

export function seconds(n: number | null | undefined): string {
  if (n == null) return UNKNOWN;
  if (n < 120) return `${n.toFixed(1)} s`;
  return `${Math.floor(n / 60)} min ${Math.round(n % 60)} s`;
}

export const time = (iso: string | null | undefined) =>
  iso ? `${iso.slice(0, 10)} ${iso.slice(11, 19)} UTC` : UNKNOWN;

export const short = (hash: string) => hash.slice(0, 12);

export const sentence = (code: string) => {
  const words = code.replaceAll("_", " ").toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
};

export function ranges(p: Partitions, limit = 6): string {
  if (p.count === 0) return "none";
  if (p.grain === "unpartitioned") return "whole table";
  const shown = p.ranges.slice(0, limit).map(([a, b]) => (a === b ? a : `${a} to ${b}`));
  const more = p.ranges.length - shown.length;
  return shown.join(", ") + (more > 0 ? `, and ${more} more ranges` : "");
}

export const grainNoun = (grain: Grain, n: number) => {
  const noun = { date: "day", week: "week", month: "month", quarter: "quarter", unpartitioned: "table" }[grain];
  return n === 1 ? noun : `${noun}s`;
};

export function ruleLabel(rule: ImpactRule): string {
  switch (rule.type) {
    case "SAME_PARTITION":
      return "same partition";
    case "ROLLING_WINDOW": {
      if (rule.window_days != null) return `trailing ${rule.window_days} days`;
      return `window -${rule.lookback_days ?? 0} / +${rule.lookahead_days ?? 0} days`;
    }
    case "CALENDAR_BUCKET":
      return `${rule.bucket} bucket`;
    case "KEY_FILTERED_JOIN":
      return "key-filtered join";
    case "KEY_FILTERED_JOIN_THEN_PARTITION":
      return `key join, then ${rule.then ? ruleLabel(rule.then) : "partition rule"}`;
    case "GLOBAL_DEPENDENCY":
      return "all partitions";
    default:
      return "unknown, widens to all";
  }
}
