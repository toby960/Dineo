/** Client-side checks that mirror the API's basic password rules (the API remains authoritative). */
export const MIN_PASSWORD_LENGTH = 10;

export function passwordProblem(current: string, next: string, confirm: string): string | null {
  if (next.length < MIN_PASSWORD_LENGTH) return `Use at least ${MIN_PASSWORD_LENGTH} characters.`;
  if (next === current) return "Choose a password different from the current one.";
  if (next !== confirm) return "The new passwords do not match.";
  return null;
}

/** Where to send a user who must replace a temporary password, preserving where they were going. */
export function passwordChangePath(next: string | null): string {
  const q = new URLSearchParams({ required: "1" });
  if (next) q.set("next", next);
  return `/account/password?${q.toString()}`;
}
