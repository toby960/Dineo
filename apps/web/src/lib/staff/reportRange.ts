/** Mirrors the server's report range rule (analytics MAX_RANGE_DAYS = 366: to − from < 366 days). */
export const MAX_REPORT_RANGE_DAYS = 366;

function dayNumber(iso: string): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!m) return null;
  return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) / 86_400_000;
}

export function reportRangeError(from: string, to: string): string | null {
  if (!from || !to) return "Choose both dates.";
  const a = dayNumber(from);
  const b = dayNumber(to);
  if (a === null || b === null) return "Enter valid dates.";
  if (b < a) return "“To” must be on or after “From”";
  if (b - a >= MAX_REPORT_RANGE_DAYS) return `Choose a range of at most ${MAX_REPORT_RANGE_DAYS} days`;
  return null;
}
