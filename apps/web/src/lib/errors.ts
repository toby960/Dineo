import { ApiError } from "./api/client";

/** Staff-facing message for an API failure (403 handled gracefully everywhere). */
export function staffError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 403 && e.code !== "CSRF_FAILED") return "You don't have permission to do that.";
    if (e.status === 401) return "Your session has expired. Please sign in again.";
    if (e.code === "NETWORK_ERROR") return "Can't reach the server. Check the connection and try again.";
    if (e.code === "VALIDATION_FAILED") return validationMessage(e.details);
    return e.message;
  }
  if (e instanceof Error) return e.message;
  return "Something went wrong";
}

export function isForbidden(e: unknown): boolean {
  return e instanceof ApiError && e.status === 403;
}

/** "body.display_name" → "Display name". */
function fieldLabel(loc: unknown[] | undefined): string {
  const last = [...(loc ?? [])].reverse().find((x) => typeof x === "string" && x !== "body");
  if (typeof last !== "string") return "This field";
  const words = last.replace(/_minor$/, "").replace(/_/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : "This field";
}

/** Readable text for a 422 VALIDATION_FAILED (pydantic detail: {loc, msg, type}). */
export function validationMessage(details: unknown[] | undefined): string {
  const d = (details?.[0] ?? {}) as { loc?: unknown[]; msg?: string; type?: string };
  if (!d.msg && !d.type) return "Please check the highlighted fields.";
  const field = fieldLabel(d.loc);
  const num = /(-?\d+(?:\.\d+)?)/.exec(d.msg ?? "")?.[1];
  switch (d.type) {
    case "string_too_long":
      return `${field} is too long${num ? ` (max ${num} characters)` : ""}.`;
    case "string_too_short":
    case "missing":
      return `${field} is required.`;
    case "string_pattern_mismatch":
      return `${field} has characters that aren't allowed.`;
    case "less_than_equal":
    case "less_than":
      return `${field} must be at most ${num ?? "the allowed maximum"}.`;
    case "greater_than_equal":
    case "greater_than":
      return `${field} must be at least ${num ?? "the allowed minimum"}.`;
    case "int_parsing":
    case "int_type":
    case "int_from_float":
      return `${field} must be a whole number.`;
    case "value_error":
      if (field === "Timezone") return "Timezone isn't recognised. Use a name like Europe/London or America/New_York.";
      return d.msg ? `${field}: ${d.msg.replace(/^Value error, /, "")}` : `${field} is not valid.`;
    default:
      return "Please check the highlighted fields.";
  }
}
