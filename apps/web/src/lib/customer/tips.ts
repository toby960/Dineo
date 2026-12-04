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
