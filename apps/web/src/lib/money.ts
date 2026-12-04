const ZERO_DECIMAL = new Set(["JPY", "KRW"]);
const THREE_DECIMAL = new Set(["BHD", "KWD"]);

export function minorExponent(currency: string): number {
  if (ZERO_DECIMAL.has(currency)) return 0;
  if (THREE_DECIMAL.has(currency)) return 3;
  return 2;
}

/** Formats integer minor units. Display only — never compute totals client-side. */
export function formatMoney(minor: number, currency: string, locale = "en-US"): string {
  const exp = minorExponent(currency);
  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency,
    minimumFractionDigits: exp,
    maximumFractionDigits: exp,
  }).format(minor / 10 ** exp);
}

/** Parses a user-entered decimal amount ("12.50") into minor units, or null if invalid. */
export function parseMoney(input: string, currency: string): number | null {
  const exp = minorExponent(currency);
  const re = exp === 0 ? /^\d+$/ : new RegExp(`^\\d+(\\.\\d{1,${exp}})?$`);
  const s = input.trim();
  if (!re.test(s)) return null;
  const [whole, frac = ""] = s.split(".");
  return Number(whole) * 10 ** exp + Number(frac.padEnd(exp, "0") || 0);
}
