import type { OrderSubmitIn } from "@/lib/api/types";

export const MAX_QTY = 50;
export const MAX_INSTRUCTIONS = 200;

export interface CartLine {
  key: string;
  menu_item_id: string;
  name: string;
  quantity: number;
  modifier_option_ids: string[];
  modifier_names: string[];
  /** Display-only estimate; the server computes real prices. */
  unit_price_minor: number;
  special_instructions: string;
}

export interface Cart {
  lines: CartLine[];
  /** Idempotency key for the pending submission of exactly these lines. */
  submission?: { key: string; fingerprint: string } | null;
}

export const emptyCart = (): Cart => ({ lines: [], submission: null });

export function lineKey(menuItemId: string, optionIds: string[], instructions: string): string {
  return [menuItemId, [...optionIds].sort().join(","), instructions.trim()].join("|");
}

export function clampQty(q: number): number {
  if (!Number.isFinite(q)) return 1;
  return Math.min(MAX_QTY, Math.max(1, Math.round(q)));
}

export function addLine(cart: Cart, line: Omit<CartLine, "key">): Cart {
  const instructions = line.special_instructions.trim().slice(0, MAX_INSTRUCTIONS);
  const key = lineKey(line.menu_item_id, line.modifier_option_ids, instructions);
  const existing = cart.lines.find((l) => l.key === key);
  const lines = existing
    ? cart.lines.map((l) => (l.key === key ? { ...l, quantity: clampQty(l.quantity + line.quantity) } : l))
    : [...cart.lines, { ...line, special_instructions: instructions, quantity: clampQty(line.quantity), key }];
  return { ...cart, lines };
}

export function setQuantity(cart: Cart, key: string, quantity: number): Cart {
  if (quantity <= 0) return removeLine(cart, key);
  return { ...cart, lines: cart.lines.map((l) => (l.key === key ? { ...l, quantity: clampQty(quantity) } : l)) };
}

export function removeLine(cart: Cart, key: string): Cart {
  return { ...cart, lines: cart.lines.filter((l) => l.key !== key) };
}

export function removeItems(cart: Cart, menuItemIds: Set<string>): Cart {
  return { ...cart, lines: cart.lines.filter((l) => !menuItemIds.has(l.menu_item_id)) };
}

export const cartCount = (cart: Cart) => cart.lines.reduce((n, l) => n + l.quantity, 0);
export const cartEstimate = (cart: Cart) => cart.lines.reduce((n, l) => n + l.unit_price_minor * l.quantity, 0);

/** Order request body. No prices or totals are ever sent. */
export function toOrderBody(cart: Cart): OrderSubmitIn {
  return {
    items: cart.lines.map((l) => ({
      menu_item_id: l.menu_item_id,
      quantity: l.quantity,
      modifier_option_ids: l.modifier_option_ids,
      special_instructions: l.special_instructions || null,
    })),
  };
}

export function fingerprint(cart: Cart): string {
  return JSON.stringify(toOrderBody(cart));
}

/**
 * Returns the Idempotency-Key for submitting the cart: generated once per distinct cart
 * content and reused on every retry until the submission succeeds (then the cart is cleared).
 */
export function ensureSubmissionKey(cart: Cart, newKey: () => string): { cart: Cart; key: string } {
  const fp = fingerprint(cart);
  if (cart.submission && cart.submission.fingerprint === fp) return { cart, key: cart.submission.key };
  const key = newKey();
  return { cart: { ...cart, submission: { key, fingerprint: fp } }, key };
}

export function parseCart(raw: string | null): Cart {
  if (!raw) return emptyCart();
  try {
    const c = JSON.parse(raw) as Cart;
    if (!Array.isArray(c.lines)) return emptyCart();
    return {
      lines: c.lines.filter((l) => typeof l.menu_item_id === "string" && typeof l.key === "string"),
      submission: c.submission ?? null,
    };
  } catch {
    return emptyCart();
  }
}

/** What the loaded menu says is sellable right now (items and modifier options). */
export interface MenuAvailability {
  /** item id → available? Items absent from the menu are not sellable. */
  items: Map<string, boolean>;
  /** modifier option id → available? */
  options: Map<string, boolean>;
}

type MenuLike = {
  categories: { items: { id: string; is_available: boolean; modifier_groups?: { options: { id: string; is_available: boolean }[] }[] }[] }[];
};

export function menuAvailability(menu: MenuLike | null | undefined): MenuAvailability | null {
  if (!menu) return null;
  const items = new Map<string, boolean>();
  const options = new Map<string, boolean>();
  for (const c of menu.categories)
    for (const i of c.items) {
      items.set(i.id, i.is_available);
      for (const g of i.modifier_groups ?? []) for (const o of g.options) options.set(o.id, o.is_available);
    }
  return { items, options };
}

/** A cart line that can no longer be ordered as-is (item or a chosen option sold out / gone). */
export function lineUnavailable(line: CartLine, avail: MenuAvailability | null): boolean {
  if (!avail) return false; // menu not loaded yet: don't guess
  if (avail.items.get(line.menu_item_id) !== true) return true;
  return line.modifier_option_ids.some((id) => avail.options.get(id) === false);
}

/** Estimate of the lines that can actually be ordered. */
export const orderableEstimate = (cart: Cart, isUnavailable: (l: CartLine) => boolean) =>
  cart.lines.reduce((n, l) => (isUnavailable(l) ? n : n + l.unit_price_minor * l.quantity), 0);

export function removeLines(cart: Cart, keys: Set<string>): Cart {
  return { ...cart, lines: cart.lines.filter((l) => !keys.has(l.key)) };
}
