/** Per-device persistence for the guest app (localStorage; nothing sensitive is stored). */
import { type Cart, emptyCart, parseCart } from "./cart";

export interface SessionRef {
  table_session_id: string;
  table_label: string;
  location_name: string;
  location_id: string;
}

function get(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function set(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    /* storage unavailable (private mode) — app still works without persistence */
  }
}

export const sessionKey = (token: string) => `ss.t.${token.slice(0, 32)}`;

export function loadSessionRef(token: string): SessionRef | null {
  try {
    return JSON.parse(get(sessionKey(token)) ?? "null") as SessionRef | null;
  } catch {
    return null;
  }
}

export const saveSessionRef = (token: string, ref: SessionRef) => set(sessionKey(token), JSON.stringify(ref));

export const loadCart = (sessionId: string): Cart => (typeof window === "undefined" ? emptyCart() : parseCart(get(`ss.cart.${sessionId}`)));
export const saveCart = (sessionId: string, cart: Cart) =>
  set(`ss.cart.${sessionId}`, cart.lines.length || cart.submission ? JSON.stringify(cart) : null);

export const markPaid = (sessionId: string) => set(`ss.paid.${sessionId}`, "1");
export const wasPaid = (sessionId: string) => get(`ss.paid.${sessionId}`) === "1";

/** Drops what this device kept for a finished visit (cart, paid flag). */
export function forgetSession(sessionId: string) {
  set(`ss.cart.${sessionId}`, null);
  set(`ss.paid.${sessionId}`, null);
}
