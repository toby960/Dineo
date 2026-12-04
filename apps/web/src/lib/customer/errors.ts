import { ApiError } from "@/lib/api/client";
import type { UnavailableDetail } from "@/lib/api/types";

export type CustomerErrorKind = "retry" | "unavailable" | "not_orderable" | "session_ended" | "invalid" | "generic";

export interface CustomerError {
  kind: CustomerErrorKind;
  title: string;
  message: string;
  /** menu_item_ids / modifier option ids reported unavailable (ORDER_ITEM_UNAVAILABLE). */
  unavailableIds: string[];
}

const ASK = "A member of staff will be happy to help.";

export function customerError(e: unknown): CustomerError {
  const base = { unavailableIds: [] as string[] };
  if (!(e instanceof ApiError)) {
    return { ...base, kind: "generic", title: "Something went wrong", message: `Please try again. ${ASK}` };
  }
  if (e.code === "NETWORK_ERROR" || e.status === 0 || e.status === 502 || e.status === 504) {
    return {
      ...base,
      kind: "retry",
      title: "Connection problem",
      message: "We couldn't reach the restaurant. Check your connection and try again — retrying won't place a duplicate order.",
    };
  }
  switch (e.code) {
    case "ORDER_ITEM_UNAVAILABLE": {
      const ids = (e.details as UnavailableDetail[])
        .flatMap((d) => [d?.menu_item_id, d?.modifier_option_id])
        .filter((x): x is string => typeof x === "string");
      return {
        kind: "unavailable",
        title: "Some items just sold out",
        message: "The highlighted items are no longer available. Remove them or choose something else, then send your order again.",
        unavailableIds: ids,
      };
    }
    case "INVALID_MODIFIERS":
      return {
        ...base,
        kind: "invalid",
        title: "Some choices need updating",
        message: "One or more options are no longer valid. Remove the item and add it again with new choices.",
      };
    case "TABLE_SESSION_NOT_ORDERABLE":
      return {
        ...base,
        kind: "not_orderable",
        title: "Ordering is closed for this table",
        message: `New orders can't be placed right now (for example after the bill was requested). ${ASK}`,
      };
    case "PAYMENT_TIMING_UNSUPPORTED":
      return { ...base, kind: "not_orderable", title: "Please order with staff", message: `Online ordering isn't available here yet. ${ASK}` };
    case "MENU_NOT_PUBLISHED":
      return { ...base, kind: "generic", title: "Menu not available", message: `The menu isn't available right now. ${ASK}` };
    case "CANCEL_WINDOW_CLOSED":
      return { ...base, kind: "generic", title: "Too late to cancel", message: `The kitchen may already be preparing it. ${ASK}` };
    case "NOTHING_TO_BILL":
      return { ...base, kind: "generic", title: "Nothing to pay yet", message: "Your bill will be ready once something has been ordered." };
    case "AMOUNT_EXCEEDS_BALANCE":
      return { ...base, kind: "generic", title: "Amount changed", message: "The amount due has changed. Please review the bill and try again." };
    case "BILL_NOT_PAYABLE":
      return { ...base, kind: "generic", title: "Bill can't be paid online", message: `This bill is already settled or closed. ${ASK}` };
    case "PROVIDER_UNAVAILABLE":
    case "PAYMENT_PROVIDER_NOT_CONFIGURED":
      return {
        ...base,
        kind: "retry",
        title: "Online payment unavailable",
        message: `You have not been charged. Try again in a moment, or ask staff to pay by card terminal or cash.`,
      };
    case "TABLE_SESSION_CLOSED":
    case "TABLE_SESSION_REQUIRED":
    case "TOKEN_EXPIRED":
    case "TOKEN_INVALID":
      return {
        ...base,
        kind: "session_ended",
        title: "Your table session has ended",
        message: `Scan the QR code on your table again to continue. ${ASK}`,
      };
    case "RATE_LIMITED":
      return { ...base, kind: "retry", title: "Please wait a moment", message: "Too many requests — try again in a few seconds." };
  }
  if (e.status === 401) {
    return { ...base, kind: "session_ended", title: "Your table session has ended", message: `Scan the QR code on your table again. ${ASK}` };
  }
  if (e.status === 422) {
    return { ...base, kind: "invalid", title: "Please check your order", message: e.message };
  }
  if (e.status >= 500) {
    return { ...base, kind: "retry", title: "Something went wrong", message: `Please try again. ${ASK}` };
  }
  return { ...base, kind: "generic", title: "Something went wrong", message: `${e.message} ${ASK}` };
}

/** Friendly copy for opening a table session from a QR code. */
export function sessionOpenError(e: unknown): { title: string; message: string } {
  if (e instanceof ApiError) {
    if (e.status === 404) return { title: "We don't recognise this table code", message: `The QR code may be old or damaged. ${ASK}` };
    if (e.code === "TABLE_OCCUPIED")
      return { title: "This table is already in use", message: `Another party has an open session at this table. ${ASK}` };
    if (e.code === "TABLE_NOT_AVAILABLE")
      return { title: "This table isn't ready yet", message: `It's being cleared or is out of service. ${ASK}` };
    if (e.status === 429) return { title: "Please wait a moment", message: "Too many attempts — try again in a minute." };
  }
  const c = customerError(e);
  return { title: c.title, message: c.message };
}
