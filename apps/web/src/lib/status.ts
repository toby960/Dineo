/** Human labels + tones for backend statuses. Colour is always paired with text. */
export type Tone = "neutral" | "info" | "success" | "warning" | "danger" | "brand";

interface StatusMeta {
  label: string;
  tone: Tone;
}

const TABLE: Record<string, StatusMeta> = {
  AVAILABLE: { label: "Available", tone: "success" },
  SESSION_OPEN: { label: "Seated", tone: "info" },
  ORDERING: { label: "Ordering", tone: "info" },
  ACTIVE_DINING: { label: "Dining", tone: "brand" },
  PAYMENT_PENDING: { label: "Paying", tone: "warning" },
  PAID_AWAITING_CLEARANCE: { label: "Paid – clear table", tone: "warning" },
  VACATED: { label: "Vacated – needs cleaning", tone: "danger" },
  CLEANING: { label: "Cleaning", tone: "neutral" },
  OUT_OF_SERVICE: { label: "Out of service", tone: "neutral" },
  PAYMENT_EXCEPTION: { label: "Payment exception", tone: "danger" },
};

const ORDER: Record<string, StatusMeta> = {
  DRAFT: { label: "Draft", tone: "neutral" },
  SUBMITTED: { label: "Submitted", tone: "info" },
  ACCEPTED: { label: "Accepted", tone: "info" },
  IN_PREPARATION: { label: "Preparing", tone: "brand" },
  READY: { label: "Ready", tone: "success" },
  SERVED: { label: "Served", tone: "neutral" },
  COMPLETED: { label: "Completed", tone: "neutral" },
  REJECTED: { label: "Rejected", tone: "danger" },
  CANCEL_REQUESTED: { label: "Cancel requested", tone: "warning" },
  CANCELLED: { label: "Cancelled", tone: "danger" },
  PARTIALLY_FULFILLED: { label: "Partially fulfilled", tone: "warning" },
};

const ITEM: Record<string, StatusMeta> = {
  QUEUED: { label: "Queued", tone: "neutral" },
  PREPARING: { label: "Preparing", tone: "brand" },
  READY: { label: "Ready", tone: "success" },
  CANCELLED: { label: "Cancelled", tone: "danger" },
  VOID: { label: "Void", tone: "danger" },
};

const TASK: Record<string, StatusMeta> = {
  OPEN: { label: "Open", tone: "warning" },
  ACKNOWLEDGED: { label: "Claimed", tone: "info" },
  IN_PROGRESS: { label: "In progress", tone: "brand" },
  COMPLETED: { label: "Done", tone: "success" },
  CANCELLED: { label: "Cancelled", tone: "neutral" },
};

const PAYMENT: Record<string, StatusMeta> = {
  PENDING: { label: "Pending", tone: "warning" },
  SUCCEEDED: { label: "Succeeded", tone: "success" },
  FAILED: { label: "Failed", tone: "danger" },
  EXCEPTION: { label: "Exception", tone: "danger" },
  PARTIALLY_REFUNDED: { label: "Partially refunded", tone: "info" },
  REFUNDED: { label: "Refunded", tone: "neutral" },
};

const BILL: Record<string, StatusMeta> = {
  OPEN: { label: "Open", tone: "info" },
  PARTIALLY_PAID: { label: "Partially paid", tone: "warning" },
  SETTLED: { label: "Paid", tone: "success" },
  VOID: { label: "Void", tone: "neutral" },
};

function lookup(map: Record<string, StatusMeta>, status: string): StatusMeta {
  return map[status] ?? { label: humanize(status), tone: "neutral" };
}

export function humanize(code: string): string {
  const s = code.replace(/_/g, " ").toLowerCase();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export const tableStatus = (s: string) => lookup(TABLE, s);
export const orderStatus = (s: string) => lookup(ORDER, s);
export const itemStatus = (s: string) => lookup(ITEM, s);
export const taskStatus = (s: string) => lookup(TASK, s);
export const paymentStatus = (s: string) => lookup(PAYMENT, s);
export const billStatus = (s: string) => lookup(BILL, s);

export const TASK_KIND_LABEL: Record<string, string> = {
  SERVE_ORDER: "Serve order",
  ASSIST_TABLE: "Assist table",
  CLEAR_TABLE: "Clear table",
  CLEAN_TABLE: "Clean table",
  OTHER: "Other",
};

export const ASSISTANCE_REASON_LABEL: Record<string, string> = {
  help: "General help",
  allergy_question: "Allergy question",
  payment: "Help with payment",
  order_issue: "Problem with order",
  other: "Something else",
};

/** Who started a payment, without exposing internal user IDs. */
export function initiatorLabel(type: string, id: string, myUserId: string): string {
  if (type === "customer") return "Guest (table QR)";
  if (type === "staff") return id === myUserId ? "You" : "Staff member";
  if (type === "system") return "System";
  return humanize(type);
}
