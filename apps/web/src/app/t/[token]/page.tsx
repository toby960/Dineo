"use client";

import clsx from "clsx";
import Link from "next/link";
import { useMemo, useState } from "react";
import { Alert, Button, EmptyState, Input, Spinner } from "@/components/ui";
import type { CustomerItemOut } from "@/lib/api/types";
import { cartCount, cartEstimate } from "@/lib/customer/cart";
import { customerError } from "@/lib/customer/errors";
import { formatMoney } from "@/lib/money";
import { useCustomer } from "./context";
import { AllergenInfo, DietaryBadges, ItemSheet } from "./ItemSheet";

export default function MenuPage() {
  const { menu, menuError, refreshMenu, cart, base, orderingOpen } = useCustomer();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<CustomerItemOut | null>(null);

  const categories = useMemo(() => {
    if (!menu) return [];
    const q = query.trim().toLowerCase();
    return menu.categories
      .map((c) => ({
        ...c,
        items: q ? c.items.filter((i) => `${i.name} ${i.description}`.toLowerCase().includes(q)) : c.items,
      }))
      .filter((c) => c.items.length > 0);
  }, [menu, query]);

  if (!menu) {
    if (menuError) {
      const c = customerError(menuError);
      return (
        <div className="flex flex-col gap-3 py-8">
          <Alert tone="warning">
            <strong>{c.title}.</strong> {c.message}
          </Alert>
          <Button variant="secondary" onClick={() => void refreshMenu()}>
            Try again
          </Button>
        </div>
      );
    }
    return (
      <div className="flex justify-center py-16 text-ink-500">
        <Spinner />
      </div>
    );
  }

  const count = cartCount(cart);
  return (
    <div className="flex flex-col gap-4">
      <h1 className="sr-only">Menu</h1>
      {!orderingOpen && (
        <Alert tone="info">Ordering is closed for this table (the bill has been requested). You can still view the menu.</Alert>
      )}
      <div className="sticky top-[57px] z-10 -mx-4 flex flex-col gap-2 bg-ink-50/95 px-4 pb-2 pt-1 backdrop-blur">
        <label htmlFor="menu-search" className="sr-only">
          Search the menu
        </label>
        <Input
          id="menu-search"
          type="search"
          placeholder="Search dishes…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="h-11"
        />
        {!query && (
          <nav aria-label="Categories" className="-mx-1 flex gap-1 overflow-x-auto pb-1">
            {menu.categories.map((c) => (
              <a
                key={c.id}
                href={`#cat-${c.id}`}
                className="shrink-0 rounded-full border border-ink-300 bg-white px-3 py-1.5 text-sm text-ink-700 hover:bg-ink-100"
              >
                {c.name}
              </a>
            ))}
          </nav>
        )}
      </div>

      {categories.length === 0 && <EmptyState title="No dishes match your search">Try another word.</EmptyState>}

      {categories.map((c) => (
        <section key={c.id} id={`cat-${c.id}`} aria-labelledby={`h-${c.id}`} className="scroll-mt-32">
          <h2 id={`h-${c.id}`} className="mb-2 text-lg font-semibold">
            {c.name}
          </h2>
          <ul className="flex flex-col gap-2">
            {c.items.map((i) => (
              <li key={i.id}>
                <button
                  type="button"
                  onClick={() => setOpen(i)}
                  disabled={!i.is_available}
                  aria-label={`${i.name}, ${formatMoney(i.price_minor, menu.currency)}${i.is_available ? "" : ", unavailable"}`}
                  className={clsx(
                    "flex w-full flex-col gap-1 rounded-xl border bg-white p-3 text-left shadow-sm",
                    i.is_available ? "border-ink-300/70 hover:border-brand-500" : "cursor-not-allowed border-ink-300/50 opacity-60",
                  )}
                >
                  <span className="flex items-baseline justify-between gap-2">
                    <span className="font-medium text-ink-900">{i.name}</span>
                    <span className="shrink-0 text-sm font-medium">{formatMoney(i.price_minor, menu.currency)}</span>
                  </span>
                  {i.description && <span className="line-clamp-2 text-sm text-ink-500">{i.description}</span>}
                  {!i.is_available && <span className="text-sm font-medium text-red-700">Unavailable right now</span>}
                  <DietaryBadges codes={i.dietary_labels} />
                  <AllergenInfo item={i} compact />
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}

      {count > 0 && (
        <div className="fixed inset-x-0 bottom-16 z-10 mx-auto max-w-md px-4">
          <Link
            href={`${base}/cart`}
            className="flex h-12 items-center justify-between rounded-xl bg-brand-600 px-4 font-medium text-white shadow-lg hover:bg-brand-700"
          >
            <span>View order ({count})</span>
            <span>{formatMoney(cartEstimate(cart), menu.currency)}</span>
          </Link>
        </div>
      )}

      {open && <ItemSheet item={open} currency={menu.currency} onClose={() => setOpen(null)} />}
    </div>
  );
}
