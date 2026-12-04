"use client";

import clsx from "clsx";
import { useState } from "react";
import { Alert, Badge, Button, Modal } from "@/components/ui";
import type { CustomerItemOut } from "@/lib/api/types";
import { addLine, MAX_INSTRUCTIONS, MAX_QTY } from "@/lib/customer/cart";
import {
  describeRule,
  estimateUnitPrice,
  optionNames,
  selectedOptionIds,
  type Selections,
  toggleOption,
  validateSelections,
} from "@/lib/customer/modifiers";
import { allergenLabel, dietaryLabel } from "@/lib/menu-codes";
import { formatMoney } from "@/lib/money";
import { useCustomer } from "./context";

export function AllergenInfo({ item, compact = false }: { item: CustomerItemOut; compact?: boolean }) {
  if (!item.allergen_info_verified) {
    return (
      <p className={clsx("text-amber-900", compact ? "text-xs" : "rounded-lg bg-amber-50 px-3 py-2 text-sm")}>
        <span aria-hidden="true">⚠ </span>
        {compact ? "Allergen info not verified — please ask staff" : item.allergen_notice ?? "Allergen info not verified — please ask staff before ordering."}
      </p>
    );
  }
  if (item.allergens.length === 0) {
    return compact ? null : (
      <p className="text-sm text-ink-700">
        No major allergens are listed for this dish. If you have an allergy, please confirm with staff before ordering.
      </p>
    );
  }
  return (
    <p className={clsx("text-ink-700", compact ? "text-xs" : "text-sm")}>
      <span className="font-medium">Contains:</span> {item.allergens.map(allergenLabel).join(", ")}
      {!compact && <span className="block text-xs text-ink-500">Tell staff about severe allergies — kitchens handle many ingredients.</span>}
    </p>
  );
}

export function DietaryBadges({ codes }: { codes: string[] }) {
  if (!codes.length) return null;
  return (
    <div className="flex flex-wrap gap-1">
      {codes.map((c) => (
        <Badge key={c} tone="success">
          {dietaryLabel(c)}
        </Badge>
      ))}
    </div>
  );
}

export function ItemSheet({ item, currency, onClose }: { item: CustomerItemOut; currency: string; onClose: () => void }) {
  const { updateCart, orderingOpen } = useCustomer();
  const [sel, setSel] = useState<Selections>({});
  const [qty, setQty] = useState(1);
  const [notes, setNotes] = useState("");
  const [showErrors, setShowErrors] = useState(false);
  const problems = validateSelections(item, sel);
  const ids = selectedOptionIds(item, sel);
  const unit = estimateUnitPrice(item, ids);
  const canAdd = item.is_available && orderingOpen;

  function add() {
    if (problems.length) {
      setShowErrors(true);
      return;
    }
    updateCart((c) =>
      addLine(c, {
        menu_item_id: item.id,
        name: item.name,
        quantity: qty,
        modifier_option_ids: ids,
        modifier_names: optionNames(item, ids),
        unit_price_minor: unit,
        special_instructions: notes,
      }),
    );
    onClose();
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={item.name}
      footer={
        <div className="flex w-full items-center gap-3">
          <div className="flex items-center rounded-lg border border-ink-300" role="group" aria-label="Quantity">
            <button
              type="button"
              className="h-11 w-11 text-lg disabled:opacity-40"
              onClick={() => setQty((q) => Math.max(1, q - 1))}
              disabled={qty <= 1}
              aria-label="Decrease quantity"
            >
              −
            </button>
            <span className="w-8 text-center font-medium" aria-live="polite">
              {qty}
            </span>
            <button
              type="button"
              className="h-11 w-11 text-lg disabled:opacity-40"
              onClick={() => setQty((q) => Math.min(MAX_QTY, q + 1))}
              disabled={qty >= MAX_QTY}
              aria-label="Increase quantity"
            >
              +
            </button>
          </div>
          <Button size="lg" className="flex-1" onClick={add} disabled={!canAdd}>
            {!item.is_available ? "Unavailable" : !orderingOpen ? "Ordering closed" : `Add · ${formatMoney(unit * qty, currency)}`}
          </Button>
        </div>
      }
    >
      <div className="flex flex-col gap-4">
        {item.description && <p className="text-sm text-ink-700">{item.description}</p>}
        <p className="font-semibold">{formatMoney(item.price_minor, currency)}</p>
        <DietaryBadges codes={item.dietary_labels} />
        <AllergenInfo item={item} />
        {!item.is_available && <Alert tone="warning">This item is currently unavailable.</Alert>}
        {item.modifier_groups.map((g) => {
          const chosen = sel[g.id] ?? [];
          const radio = g.max_select === 1;
          const problem = showErrors ? problems.find((p) => p.groupId === g.id) : undefined;
          return (
            <fieldset key={g.id} className="flex flex-col gap-2" aria-describedby={`rule-${g.id}`}>
              <legend className="flex w-full items-baseline justify-between gap-2">
                <span className="font-medium">{g.name}</span>
                <span id={`rule-${g.id}`} className={clsx("text-xs", g.min_select > 0 ? "text-brand-700" : "text-ink-500")}>
                  {describeRule(g)}
                </span>
              </legend>
              {g.options.map((o) => {
                const checked = chosen.includes(o.id);
                const atMax = !radio && !checked && chosen.length >= g.max_select;
                return (
                  <label
                    key={o.id}
                    className={clsx(
                      "flex min-h-12 items-center gap-3 rounded-lg border px-3",
                      checked ? "border-brand-500 bg-brand-50" : "border-ink-300 bg-white",
                      (!o.is_available || atMax) && "opacity-50",
                    )}
                  >
                    <input
                      type={radio ? "radio" : "checkbox"}
                      name={`g-${g.id}`}
                      checked={checked}
                      disabled={!o.is_available || atMax}
                      onChange={() => setSel((s) => ({ ...s, [g.id]: toggleOption(g, s[g.id] ?? [], o.id) }))}
                      className="h-4 w-4 accent-brand-600"
                    />
                    <span className="flex-1 text-sm">
                      {o.name}
                      {!o.is_available && <span className="ml-1 text-xs text-ink-500">(unavailable)</span>}
                    </span>
                    {o.price_delta_minor > 0 && <span className="text-sm text-ink-700">+{formatMoney(o.price_delta_minor, currency)}</span>}
                  </label>
                );
              })}
              {problem && (
                <p className="text-sm text-red-700" role="alert">
                  {problem.message}
                </p>
              )}
            </fieldset>
          );
        })}
        <div className="flex flex-col gap-1">
          <label htmlFor="notes" className="text-sm font-medium">
            Special instructions <span className="font-normal text-ink-500">(optional)</span>
          </label>
          <textarea
            id="notes"
            maxLength={MAX_INSTRUCTIONS}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="e.g. no onions"
            aria-describedby="notes-count"
            className="min-h-20 w-full rounded-lg border border-ink-300 bg-white px-3 py-2 text-sm focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-500/20"
          />
          <p id="notes-count" className="text-right text-xs text-ink-500">
            {notes.length}/{MAX_INSTRUCTIONS}
          </p>
          <p className="text-xs text-ink-500">For allergies, please also tell a member of staff.</p>
        </div>
      </div>
    </Modal>
  );
}
