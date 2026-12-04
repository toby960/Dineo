import type { BillOut } from "./api/types";

/** Display helper; the server's balance_due_minor is authoritative. */
export function balanceDue(b: Pick<BillOut, "balance_due_minor">): number {
  return Math.max(0, b.balance_due_minor);
}
