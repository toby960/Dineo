"use client";

import clsx from "clsx";
import { useState } from "react";
import { Alert, Button, Icon, Modal, type IconName } from "@/components/ui";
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

/* ------------------------------------------------------------------ presentation helpers */

type Visual = { icon: IconName; tile: string; glyph: string };

const VISUALS: { match: RegExp; visual: Visual }[] = [
  {
    match: /drink|bar|beverage|wine|cocktail|beer|coffee|tea|juice/i,
    visual: { icon: "wine", tile: "from-sky-100 to-sky-50 ring-sky-200/80", glyph: "text-sky-800" },
  },
  {
    match: /dessert|sweet|pudding|cake|pastr/i,
    visual: { icon: "cake", tile: "from-rose-100 to-rose-50 ring-rose-200/80", glyph: "text-rose-700" },
  },
  {
    match: /starter|appeti|small|soup|snack|side|share/i,
    visual: { icon: "soup", tile: "from-amber-100 to-amber-50 ring-amber-200/80", glyph: "text-amber-800" },
  },
  {
    match: /main|entr|grill|plate|burger|pasta|pizza/i,
    visual: { icon: "utensils", tile: "from-brand-100 to-brand-50 ring-brand-200/80", glyph: "text-brand-700" },
  },
];
const FALLBACK: Visual = { icon: "sparkles", tile: "from-ink-200 to-ink-100 ring-ink-300", glyph: "text-ink-700" };

export function visualFor(category?: string): Visual {
  if (!category) return FALLBACK;
  return VISUALS.find((v) => v.match.test(category))?.visual ?? FALLBACK;
}

/** Decorative dish tile: the item photo when the menu has one, else a warm category glyph. */
export function DishTile({
  category,
  image,
  muted = false,
  className,
  iconClassName,
}: {
  category?: string;
  image?: string | null;
  muted?: boolean;
  className?: string;
  iconClassName?: string;
}) {
  const [broken, setBroken] = useState(false);
  const v = visualFor(category);
  const showImage = !!image && !broken && /^(https:\/\/|\/)/.test(image);
  return (
    <span
      aria-hidden="true"
      className={clsx(
        "relative inline-flex shrink-0 items-center justify-center overflow-hidden bg-gradient-to-br ring-1 ring-inset",
        muted ? "from-ink-100 to-ink-50 ring-ink-200 grayscale" : v.tile,
        className ?? "h-20 w-20 rounded-2xl",
      )}
    >
      {showImage ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={image} alt="" loading="lazy" onError={() => setBroken(true)} className="absolute inset-0 h-full w-full object-cover" />
      ) : (
        <>
          <span className="absolute -right-4 -top-4 h-12 w-12 rounded-full bg-white/45" />
          <span className="absolute -bottom-5 -left-3 h-10 w-10 rounded-full bg-white/35" />
          <Icon name={v.icon} className={clsx("relative", muted ? "text-ink-500" : v.glyph, iconClassName ?? "h-8 w-8")} strokeWidth={1.5} />
        </>
      )}
    </span>
  );
}

export function AllergenInfo({ item, compact = false }: { item: CustomerItemOut; compact?: boolean }) {
  if (!item.allergen_info_verified) {
    return compact ? (
      <p className="inline-flex items-start gap-1.5 self-start rounded-lg bg-amber-50 px-2 py-1 text-xs font-medium text-amber-900 ring-1 ring-inset ring-amber-200/80">
        <Icon name="alert" className="mt-px h-3.5 w-3.5 text-amber-700" strokeWidth={2} />
        Allergen info not verified — please ask staff
      </p>
    ) : (
      <p className="flex items-start gap-2.5 rounded-xl bg-amber-50 px-3.5 py-3 text-sm text-amber-900 ring-1 ring-inset ring-amber-200/80">
        <Icon name="alert" className="mt-0.5 h-4 w-4 text-amber-700" strokeWidth={2} />
        <span>{item.allergen_notice ?? "Allergen info not verified — please ask staff before ordering."}</span>
      </p>
    );
  }
  if (item.allergens.length === 0) {
    return compact ? null : (
      <p className="flex items-start gap-2.5 rounded-xl bg-ink-50 px-3.5 py-3 text-sm text-ink-700 ring-1 ring-inset ring-ink-200">
        <Icon name="shield" className="mt-0.5 h-4 w-4 text-ink-500" />
        <span>No major allergens are listed for this dish. If you have an allergy, please confirm with staff before ordering.</span>
      </p>
    );
  }
  return compact ? (
    <p className="text-xs text-ink-500">
      <span className="font-semibold text-ink-700">Contains:</span> {item.allergens.map(allergenLabel).join(", ")}
    </p>
  ) : (
    <p className="flex items-start gap-2.5 rounded-xl bg-ink-50 px-3.5 py-3 text-sm text-ink-700 ring-1 ring-inset ring-ink-200">
      <Icon name="info" className="mt-0.5 h-4 w-4 text-ink-500" />
      <span>
        <span className="font-semibold text-ink-900">Contains:</span> {item.allergens.map(allergenLabel).join(", ")}
        <span className="mt-0.5 block text-xs text-ink-500">Tell staff about severe allergies — kitchens handle many ingredients.</span>
      </span>
    </p>
  );
}

export function DietaryBadges({ codes }: { codes: string[] }) {
  if (!codes.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {codes.map((c) => (
        <span
          key={c}
          className={clsx(
            "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset",
            c === "spicy" ? "bg-red-50 text-red-800 ring-red-200/80" : "bg-emerald-50 text-emerald-800 ring-emerald-200/80",
          )}
        >
          <Icon name={c === "spicy" ? "flame" : "leaf"} className="h-3 w-3" strokeWidth={2} />
          {dietaryLabel(c)}
        </span>
      ))}
    </div>
  );
}

/** Pill quantity stepper used by the item sheet and cart. */
export function Stepper({
  value,
  onDecrease,
  onIncrease,
  decreaseLabel,
  increaseLabel,
  groupLabel,
  canDecrease = true,
  canIncrease = true,
  size = "md",
}: {
  value: number;
  onDecrease: () => void;
  onIncrease: () => void;
  decreaseLabel: string;
  increaseLabel: string;
  groupLabel: string;
  canDecrease?: boolean;
  canIncrease?: boolean;
  size?: "md" | "lg";
}) {
  const btn = clsx(
    "inline-flex items-center justify-center rounded-full bg-white text-ink-900 shadow-xs ring-1 ring-inset ring-ink-200 transition-all hover:ring-ink-300 active:scale-95 disabled:cursor-not-allowed disabled:bg-transparent disabled:text-ink-400 disabled:shadow-none disabled:ring-transparent",
    size === "lg" ? "h-10 w-10" : "h-9 w-9",
  );
  return (
    <div className="inline-flex items-center gap-1 rounded-full bg-ink-100 p-1 ring-1 ring-inset ring-ink-200" role="group" aria-label={groupLabel}>
      <button type="button" className={btn} onClick={onDecrease} disabled={!canDecrease} aria-label={decreaseLabel}>
        <Icon name="minus" className="h-4 w-4" strokeWidth={2.25} />
      </button>
      <span className={clsx("tabular text-center font-semibold text-ink-900", size === "lg" ? "w-8 text-base" : "w-7 text-sm")} aria-live="polite">
        {value}
      </span>
      <button type="button" className={btn} onClick={onIncrease} disabled={!canIncrease} aria-label={increaseLabel}>
        <Icon name="plus" className="h-4 w-4" strokeWidth={2.25} />
      </button>
    </div>
  );
}

/* ------------------------------------------------------------------ item sheet */

export function ItemSheet({
  item,
  currency,
  category,
  onClose,
}: {
  item: CustomerItemOut;
  currency: string;
  category?: string;
  onClose: () => void;
}) {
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
          <Stepper
            value={qty}
            groupLabel="Quantity"
            decreaseLabel="Decrease quantity"
            increaseLabel="Increase quantity"
            onDecrease={() => setQty((q) => Math.max(1, q - 1))}
            onIncrease={() => setQty((q) => Math.min(MAX_QTY, q + 1))}
            canDecrease={qty > 1}
            canIncrease={qty < MAX_QTY}
            size="lg"
          />
          <Button size="lg" className="tabular flex-1 rounded-full" onClick={add} disabled={!canAdd}>
            {!item.is_available ? "Unavailable" : !orderingOpen ? "Ordering closed" : `Add · ${formatMoney(unit * qty, currency)}`}
          </Button>
        </div>
      }
    >
      <div className="flex flex-col gap-5">
        <div className="-mx-6 -mt-5 flex items-center gap-4 border-b border-ink-100 bg-gradient-to-b from-ink-50 to-white px-6 py-5">
          <DishTile category={category} image={item.image_url} muted={!item.is_available} className="h-24 w-24 rounded-3xl" iconClassName="h-10 w-10" />
          <div className="flex min-w-0 flex-col gap-1.5">
            {category && <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-brand-700">{category}</p>}
            <p className="tabular font-display text-[1.75rem] font-semibold leading-none tracking-[-0.02em] text-ink-900">
              {formatMoney(item.price_minor, currency)}
            </p>
            <DietaryBadges codes={item.dietary_labels} />
          </div>
        </div>
        {item.description && <p className="text-[15px] leading-relaxed text-ink-700">{item.description}</p>}
        <AllergenInfo item={item} />
        {!item.is_available && <Alert tone="warning">This item is currently unavailable.</Alert>}
        {item.modifier_groups.map((g) => {
          const chosen = sel[g.id] ?? [];
          const radio = g.max_select === 1;
          const problem = showErrors ? problems.find((p) => p.groupId === g.id) : undefined;
          return (
            <fieldset key={g.id} className="flex flex-col gap-2" aria-describedby={`rule-${g.id}`}>
              <legend className="mb-2 flex w-full items-center justify-between gap-2">
                <span className="font-semibold tracking-[-0.01em] text-ink-900">{g.name}</span>
                <span
                  id={`rule-${g.id}`}
                  className={clsx(
                    "rounded-full px-2.5 py-0.5 text-[11px] font-semibold ring-1 ring-inset",
                    g.min_select > 0 ? "bg-brand-50 text-brand-800 ring-brand-200/70" : "bg-ink-100 text-ink-600 ring-ink-200",
                  )}
                >
                  {describeRule(g)}
                </span>
              </legend>
              {g.options.map((o) => {
                const checked = chosen.includes(o.id);
                const atMax = !radio && !checked && chosen.length >= g.max_select;
                const off = !o.is_available || atMax;
                return (
                  <label
                    key={o.id}
                    className={clsx(
                      "flex min-h-[3.25rem] items-center gap-3 rounded-2xl border px-4 transition-all",
                      checked
                        ? "border-brand-500 bg-brand-50 shadow-xs ring-2 ring-brand-500/15"
                        : off
                          ? "cursor-not-allowed border-ink-200 bg-ink-50"
                          : "cursor-pointer border-ink-200 bg-white hover:border-ink-300 hover:shadow-xs",
                      problem && !checked && "border-red-300",
                    )}
                  >
                    <input
                      type={radio ? "radio" : "checkbox"}
                      name={`g-${g.id}`}
                      checked={checked}
                      disabled={off}
                      onChange={() => setSel((s) => ({ ...s, [g.id]: toggleOption(g, s[g.id] ?? [], o.id) }))}
                      className="h-[18px] w-[18px] shrink-0 accent-brand-600"
                    />
                    <span className={clsx("flex-1 text-sm", checked ? "font-semibold text-ink-900" : off ? "text-ink-500" : "text-ink-800")}>
                      {o.name}
                      {!o.is_available && <span className="ml-1 text-xs text-ink-500">{" "}(unavailable)</span>}
                    </span>
                    {o.price_delta_minor > 0 && (
                      <span className={clsx("tabular text-sm font-medium", checked ? "text-brand-800" : "text-ink-600")}>
                        +{formatMoney(o.price_delta_minor, currency)}
                      </span>
                    )}
                  </label>
                );
              })}
              {problem && (
                <p className="flex items-center gap-1.5 text-sm font-medium text-red-700" role="alert">
                  <Icon name="alert" className="h-4 w-4" strokeWidth={2} />
                  {problem.message}
                </p>
              )}
            </fieldset>
          );
        })}
        <div className="flex flex-col gap-1.5">
          <label htmlFor="notes" className="flex items-center gap-1.5 text-sm font-semibold text-ink-900">
            <Icon name="note" className="h-4 w-4 text-ink-500" />
            Special instructions <span className="font-normal text-ink-500">(optional)</span>
          </label>
          <textarea
            id="notes"
            maxLength={MAX_INSTRUCTIONS}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="e.g. no onions"
            aria-describedby="notes-count"
            className="min-h-20 w-full rounded-2xl border border-ink-200 bg-ink-50 px-3.5 py-2.5 text-sm text-ink-900 transition-[border-color,box-shadow,background-color] placeholder:text-ink-500 focus:border-brand-500 focus:bg-white focus:outline-none focus:ring-4 focus:ring-brand-500/15"
          />
          <div className="flex items-start justify-between gap-3 text-xs text-ink-500">
            <p>For allergies, please also tell a member of staff.</p>
            <p id="notes-count" className="tabular shrink-0">
              {notes.length}/{MAX_INSTRUCTIONS}
            </p>
          </div>
        </div>
      </div>
    </Modal>
  );
}
