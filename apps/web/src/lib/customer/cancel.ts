/** Guests may cancel only while the server says so: status still SUBMITTED/ACCEPTED and before
 * `cancellable_until` (null = cancelling is not allowed, e.g. a 0-second window). */
export function canGuestCancel(o: { status: string; cancellable_until?: string | null }, nowMs: number): boolean {
  if (o.status !== "SUBMITTED" && o.status !== "ACCEPTED") return false;
  if (!o.cancellable_until) return false;
  const until = Date.parse(o.cancellable_until);
  return Number.isFinite(until) && nowMs < until;
}

/** Milliseconds until the next cancel window closes (for a re-render timer), or null. */
export function nextCancelDeadline(orders: { status: string; cancellable_until?: string | null }[], nowMs: number): number | null {
  let next: number | null = null;
  for (const o of orders) {
    if (!canGuestCancel(o, nowMs)) continue;
    const ms = Date.parse(o.cancellable_until!) - nowMs;
    if (next === null || ms < next) next = ms;
  }
  return next;
}
