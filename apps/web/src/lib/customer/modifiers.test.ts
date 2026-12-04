import { describe, expect, it } from "vitest";
import type { CustomerGroupOut, CustomerItemOut } from "@/lib/api/types";
import { describeRule, estimateUnitPrice, selectedOptionIds, toggleOption, validateSelections } from "./modifiers";

const opt = (id: string, delta = 0, is_available = true) => ({ id, name: id, price_delta_minor: delta, is_available });
const doneness: CustomerGroupOut = {
  id: "g1",
  name: "Doneness",
  min_select: 1,
  max_select: 1,
  options: [opt("rare"), opt("medium"), opt("well", 0, false)],
};
const addons: CustomerGroupOut = {
  id: "g2",
  name: "Add-ons",
  min_select: 0,
  max_select: 2,
  options: [opt("bacon", 250), opt("cheese", 150), opt("egg", 150)],
};
const item = {
  id: "i1",
  name: "Burger",
  description: "",
  price_minor: 1895,
  image_url: null,
  allergens: [],
  allergen_info_verified: true,
  allergen_notice: null,
  dietary_labels: [],
  is_available: true,
  modifier_groups: [doneness, addons],
} satisfies CustomerItemOut;

describe("modifier selection", () => {
  it("describes rules", () => {
    expect(describeRule(doneness)).toBe("Required · choose 1");
    expect(describeRule(addons)).toBe("Optional · choose up to 2");
    expect(describeRule({ min_select: 1, max_select: 3 })).toBe("Required · choose 1 to 3");
  });

  it("single-choice groups behave like radios", () => {
    let s = toggleOption(doneness, [], "rare");
    s = toggleOption(doneness, s, "medium");
    expect(s).toEqual(["medium"]);
    expect(toggleOption(doneness, s, "medium")).toEqual(["medium"]); // required radio stays selected
  });

  it("refuses unavailable options and enforces max", () => {
    expect(toggleOption(doneness, [], "well")).toEqual([]);
    let s = toggleOption(addons, [], "bacon");
    s = toggleOption(addons, s, "cheese");
    expect(toggleOption(addons, s, "egg")).toEqual(["bacon", "cheese"]);
    expect(toggleOption(addons, s, "bacon")).toEqual(["cheese"]);
  });

  it("validates min/max", () => {
    expect(validateSelections(item, {})).toEqual([{ groupId: "g1", message: "Please choose an option for Doneness." }]);
    expect(validateSelections(item, { g1: ["rare"] })).toEqual([]);
    expect(validateSelections(item, { g1: ["rare"], g2: ["bacon", "cheese", "egg"] })[0].groupId).toBe("g2");
    // an unavailable choice does not count towards the minimum
    expect(validateSelections(item, { g1: ["well"] })).toHaveLength(1);
  });

  it("orders option ids by group and estimates price", () => {
    const ids = selectedOptionIds(item, { g2: ["cheese", "bacon"], g1: ["rare"] });
    expect(ids).toEqual(["rare", "bacon", "cheese"]);
    expect(estimateUnitPrice(item, ids)).toBe(1895 + 250 + 150);
  });
});
