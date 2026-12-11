/** Tip for a chosen percentage of the amount being paid (round half up to a minor unit). */
export function tipFor(amountMinor: number, percent: number): number {
  if (amountMinor <= 0 || percent <= 0) return 0;
  return Math.floor((amountMinor * percent) / 100 + 0.5);
}

/** Server rule: 0 ≤ tip ≤ amount. */
export function clampTip(tipMinor: number, amountMinor: number): number {
  return Math.max(0, Math.min(tipMinor, amountMinor));
}

/** For a payment provider redirect: append the return path only for our own fake provider. */
export function withReturnPath(redirectUrl: string, returnPath: string, origin: string): string {
  try {
    const u = new URL(redirectUrl, origin);
    if (u.origin === origin && u.pathname.startsWith("/fake-pay/")) {
      u.searchParams.set("return", returnPath);
      return u.toString();
    }
  } catch {
    /* fall through */
  }
  return redirectUrl;
}

/** Only same-origin relative paths are accepted as a return target (no open redirects). */
export function safeReturnPath(p: string | null | undefined): string | null {
  if (!p || !p.startsWith("/") || p.startsWith("//") || p.includes("\\")) return null;
  return p;
}

/** Split "number of people": a whole number 2–20, or null while the input is invalid. */
export const MIN_SPLIT_PARTS = 2;
export const MAX_SPLIT_PARTS = 20;
export function parseSplitParts(raw: string): number | null {
  if (!/^\s*\d+\s*$/.test(raw)) return null;
  const n = Number(raw);
  return n >= MIN_SPLIT_PARTS && n <= MAX_SPLIT_PARTS ? n : null;
}
/** On blur: round and clamp whatever was typed (2.5 → 3, 1 → 2, 99 → 20, junk → 2). */
export function normalizeSplitParts(raw: string): number {
  const n = Math.round(Number(raw));
  if (!Number.isFinite(n)) return MIN_SPLIT_PARTS;
  return Math.max(MIN_SPLIT_PARTS, Math.min(MAX_SPLIT_PARTS, n));
}

/**
 * The tip that will actually be charged. An invalid custom tip (unparseable, or more than the
 * amount) counts as 0, so the Pay label never shows an amount that cannot be paid.
 */
export function effectiveTip(
  choice: string,
  amountMinor: number,
  customTipMinor: number | null,
): { tip: number; customInvalid: boolean } {
  if (choice === "none") return { tip: 0, customInvalid: false };
  if (choice === "custom") {
    const invalid = customTipMinor === null || customTipMinor < 0 || customTipMinor > amountMinor;
    return { tip: invalid ? 0 : customTipMinor, customInvalid: invalid };
  }
  return { tip: clampTip(tipFor(amountMinor, Number(choice)), amountMinor), customInvalid: false };
}
