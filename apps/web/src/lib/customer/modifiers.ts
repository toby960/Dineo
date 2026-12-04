import type { CustomerGroupOut, CustomerItemOut } from "@/lib/api/types";

/** groupId -> selected option ids (in selection order). */
export type Selections = Record<string, string[]>;

export interface GroupProblem {
  groupId: string;
  message: string;
}

export function describeRule(g: Pick<CustomerGroupOut, "min_select" | "max_select">): string {
  const { min_select: min, max_select: max } = g;
  if (min === 0) return max === 1 ? "Optional · choose up to 1" : `Optional · choose up to ${max}`;
  if (min === max) return `Required · choose ${min}`;
  return `Required · choose ${min} to ${max}`;
}

/**
 * Toggles an option respecting max_select. Single-choice groups (max 1) behave like radios
 * (selecting replaces). Multi-choice groups refuse to exceed max (returns unchanged).
 */
export function toggleOption(group: CustomerGroupOut, current: string[], optionId: string): string[] {
  const opt = group.options.find((o) => o.id === optionId);
  if (!opt || !opt.is_available) return current;
  if (current.includes(optionId)) {
    if (group.max_select === 1 && group.min_select === 1) return current; // radio: keep one chosen
    return current.filter((id) => id !== optionId);
  }
  if (group.max_select === 1) return [optionId];
  if (current.length >= group.max_select) return current;
  return [...current, optionId];
}

/** Client-side mirror of the server's min/max rule (the server still validates). */
export function validateSelections(item: Pick<CustomerItemOut, "modifier_groups">, sel: Selections): GroupProblem[] {
  const problems: GroupProblem[] = [];
  for (const g of item.modifier_groups) {
    const chosen = (sel[g.id] ?? []).filter((id) => g.options.some((o) => o.id === id && o.is_available));
    if (chosen.length < g.min_select) {
      problems.push({
        groupId: g.id,
        message: g.min_select === 1 ? `Please choose an option for ${g.name}.` : `Please choose at least ${g.min_select} for ${g.name}.`,
      });
    } else if (chosen.length > g.max_select) {
      problems.push({ groupId: g.id, message: `Choose at most ${g.max_select} for ${g.name}.` });
    }
  }
  return problems;
}

/** Flattened option ids in group order (stable for cart line identity). */
export function selectedOptionIds(item: Pick<CustomerItemOut, "modifier_groups">, sel: Selections): string[] {
  return item.modifier_groups.flatMap((g) => g.options.filter((o) => (sel[g.id] ?? []).includes(o.id)).map((o) => o.id));
}

/** Display-only unit price estimate (server recalculates the real price). */
export function estimateUnitPrice(item: CustomerItemOut, optionIds: string[]): number {
  let total = item.price_minor;
  for (const g of item.modifier_groups) for (const o of g.options) if (optionIds.includes(o.id)) total += o.price_delta_minor;
  return total;
}

export function optionNames(item: CustomerItemOut, optionIds: string[]): string[] {
  return item.modifier_groups.flatMap((g) => g.options.filter((o) => optionIds.includes(o.id)).map((o) => o.name));
}
