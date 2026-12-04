/**
 * Thin fetch wrapper for the SmartServe API (same-origin, proxied to FastAPI).
 * - Sends cookies; echoes the CSRF cookie on unsafe methods (double-submit, ADR-0006).
 * - Parses the standard error envelope into ApiError.
 * - Server is authoritative: never send prices/totals the server should compute.
 */

export type AuthKind = "staff" | "customer";

export interface ApiErrorBody {
  code: string;
  message: string;
  details: unknown[];
  correlation_id: string | null;
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly details: unknown[] = [],
    public readonly correlationId: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const CSRF_COOKIE: Record<AuthKind, string> = { staff: "ss_csrf", customer: "ss_table_csrf" };
const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.split("; ").find((c) => c.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.slice(name.length + 1)) : null;
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  auth?: AuthKind;
  idempotencyKey?: string;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

export async function api<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const method = (opts.method ?? "GET").toUpperCase();
  const headers: Record<string, string> = { Accept: "application/json", ...opts.headers };
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  if (UNSAFE.has(method)) {
    const csrf = readCookie(CSRF_COOKIE[opts.auth ?? "staff"]);
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  if (opts.idempotencyKey) headers["Idempotency-Key"] = opts.idempotencyKey;

  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      credentials: "same-origin",
      cache: "no-store",
      signal: opts.signal,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "NETWORK_ERROR", "Network unavailable. Please check your connection.");
  }
  if (res.status === 401 && (opts.auth ?? "staff") === "staff" && !path.startsWith("/api/v1/auth/login")) {
    notifyStaffUnauthorized();
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  const data = text ? safeJson(text) : null;
  if (!res.ok) {
    const err = (data as { error?: ApiErrorBody } | null)?.error;
    throw new ApiError(
      res.status,
      err?.code ?? "HTTP_ERROR",
      err?.message ?? `Request failed (${res.status})`,
      err?.details ?? [],
      err?.correlation_id ?? res.headers.get("x-correlation-id"),
    );
  }
  return data as T;
}

/** Fired when a staff request is rejected as unauthenticated (expired/revoked session). */
export const STAFF_UNAUTHORIZED_EVENT = "ss:staff-unauthorized";

function notifyStaffUnauthorized() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(STAFF_UNAUTHORIZED_EVENT));
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  if (e instanceof Error) return e.message;
  return "Something went wrong";
}
