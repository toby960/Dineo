import { describe, expect, it } from "vitest";
import { addLine, cartCount, cartEstimate, emptyCart, ensureSubmissionKey, parseCart, removeItems, setQuantity, toOrderBody } from "./cart";

const burger = {
  menu_item_id: "burger",
  name: "Burger",
  quantity: 1,
  modifier_option_ids: ["rare", "bacon"],
  modifier_names: ["Rare", "Bacon"],
  unit_price_minor: 2145,
  special_instructions: "",
};

describe("cart", () => {
  it("merges identical lines and keeps different modifiers separate", () => {
    let c = addLine(emptyCart(), burger);
    c = addLine(c, { ...burger, modifier_option_ids: ["bacon", "rare"] });
    c = addLine(c, { ...burger, modifier_option_ids: ["medium"] });
    expect(c.lines).toHaveLength(2);
    expect(c.lines[0].quantity).toBe(2);
    expect(cartCount(c)).toBe(3);
    expect(cartEstimate(c)).toBe(3 * 2145);
  });

  it("clamps quantity and trims instructions to 200 chars", () => {
    let c = addLine(emptyCart(), { ...burger, quantity: 99, special_instructions: `  ${"x".repeat(250)}  ` });
    expect(c.lines[0].quantity).toBe(50);
    expect(c.lines[0].special_instructions).toHaveLength(200);
    c = setQuantity(c, c.lines[0].key, 0);
    expect(c.lines).toHaveLength(0);
  });

  it("never sends prices in the order body", () => {
    const body = toOrderBody(addLine(emptyCart(), { ...burger, special_instructions: "no pickles" }));
    expect(body).toEqual({
      items: [{ menu_item_id: "burger", quantity: 1, modifier_option_ids: ["rare", "bacon"], special_instructions: "no pickles" }],
    });
    expect(JSON.stringify(body)).not.toContain("price");
  });

  it("reuses the idempotency key until the cart changes", () => {
    let n = 0;
    const gen = () => `key-${++n}`;
    const c = addLine(emptyCart(), burger);
    const first = ensureSubmissionKey(c, gen);
    const retry = ensureSubmissionKey(first.cart, gen);
    expect(retry.key).toBe(first.key);
    const changed = ensureSubmissionKey(setQuantity(retry.cart, c.lines[0].key, 2), gen);
    expect(changed.key).not.toBe(first.key);
  });

  it("removes unavailable items and survives corrupt storage", () => {
    const c = addLine(addLine(emptyCart(), burger), { ...burger, menu_item_id: "fries", name: "Fries" });
    expect(removeItems(c, new Set(["burger"])).lines.map((l) => l.menu_item_id)).toEqual(["fries"]);
    expect(parseCart("{not json")).toEqual(emptyCart());
    expect(parseCart(JSON.stringify(c)).lines).toHaveLength(2);
  });
});
