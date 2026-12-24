const PATTERN = /^([+-]?)(\d+)(?:\.(\d+))?$/;

function parse(value: string): { units: bigint; scale: number } | null {
  const match = PATTERN.exec(value);
  if (!match) return null;
  const [, sign, whole = "", fraction = ""] = match;
  const units = BigInt(whole + fraction);
  return { units: sign === "-" ? -units : units, scale: fraction.length };
}

/** `after - before` without floating point. `null` when either side is unknown or not a decimal. */
export function delta(
  before: string | number | null | undefined,
  after: string | number | null | undefined,
): string | null {
  if (before == null || after == null) return null;
  const a = parse(String(before));
  const b = parse(String(after));
  if (!a || !b) return null;
  const scale = Math.max(a.scale, b.scale);
  const units = b.units * 10n ** BigInt(scale - b.scale) - a.units * 10n ** BigInt(scale - a.scale);
  if (units === 0n) return "0";
  const digits = (units < 0n ? -units : units).toString().padStart(scale + 1, "0");
  const whole = digits.slice(0, digits.length - scale);
  const fraction = scale ? `.${digits.slice(-scale)}` : "";
  return `${units < 0n ? "-" : "+"}${whole}${fraction}`;
}
