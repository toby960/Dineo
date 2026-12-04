import { ApiError } from "./api/client";

/** Staff-facing message for an API failure (403 handled gracefully everywhere). */
export function staffError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 403 && e.code !== "CSRF_FAILED") return "You don't have permission to do that.";
    if (e.status === 401) return "Your session has expired. Please sign in again.";
    if (e.code === "NETWORK_ERROR") return "Can't reach the server. Check the connection and try again.";
    if (e.code === "VALIDATION_FAILED" && Array.isArray(e.details) && e.details.length) {
      const d = e.details[0] as { loc?: unknown[]; msg?: string };
      const field = d.loc?.filter((x) => x !== "body").join(".");
      return `${e.message}${field ? ` — ${field}` : ""}${d.msg ? `: ${d.msg}` : ""}`;
    }
    return e.message;
  }
  if (e instanceof Error) return e.message;
  return "Something went wrong";
}

export function isForbidden(e: unknown): boolean {
  return e instanceof ApiError && e.status === 403;
}
