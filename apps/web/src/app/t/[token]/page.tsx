"use client";

import clsx from "clsx";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, EmptyState, Icon, Input, Skeleton, Spinner } from "@/components/ui";
import type { CustomerItemOut } from "@/lib/api/types";
import { cartCount, cartEstimate } from "@/lib/customer/cart";
import { customerError } from "@/lib/customer/errors";
import { formatMoney } from "@/lib/money";
import { useCustomer } from "./context";
import { AllergenInfo, DietaryBadges, DishTile, ItemSheet } from "./ItemSheet";

export default function MenuPage() {
  const { menu, menuError, refreshMenu, cart, base, orderingOpen } = useCustomer();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<{ item: CustomerItemOut; category: string } | null>(null);
  const [active, setActive] = useState<string | null>(null);
  const railRef = useRef<HTMLElement>(null);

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

  // Highlight the category chip for the section currently under the sticky rail.
  useEffect(() => {
    if (query || categories.length === 0 || typeof IntersectionObserver === "undefined") return;
    const seen = new Map<string, boolean>();
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) seen.set(e.target.id.replace(/^cat-/, ""), e.isIntersecting);
        const first = categories.find((c) => seen.get(c.id));
        if (first) setActive(first.id);
      },
      { rootMargin: "-140px 0px -55% 0px" },
    );
    for (const c of categories) {
      const el = document.getElementById(`cat-${c.id}`);
      if (el) io.observe(el);
    }
    return () => io.disconnect();
  }, [categories, query]);

  // Keep the active chip in view inside the horizontal rail (never scrolls the page).
  useEffect(() => {
    const rail = railRef.current;
    if (!rail || !active) return;
    const chip = rail.querySelector<HTMLElement>(`[data-cat="${active}"]`);
    if (chip) rail.scrollTo({ left: chip.offsetLeft - rail.clientWidth / 2 + chip.clientWidth / 2, behavior: "smooth" });
  }, [active]);

  if (!menu) {
    if (menuError) {
      const c = customerError(menuError);
      return (
        <div className="flex flex-col gap-3 py-8">
          <Alert tone="warning">
            <strong>{c.title}.</strong> {c.message}
          </Alert>
          <Button variant="secondary" onClick={() => void refreshMenu()}>
            <Icon name="refresh" className="h-4 w-4" />
            Try again
          </Button>
        </div>
      );
    }
    return (
      <div className="flex flex-col gap-4 py-2">
        <div className="flex justify-center text-brand-600">
          <Spinner />
        </div>
        {[0, 1, 2].map((i) => (
          <div key={i} className="flex gap-4 rounded-2xl border border-ink-200 bg-white p-4 shadow-card">
            <Skeleton className="h-20 w-20 rounded-2xl" />
            <div className="flex flex-1 flex-col gap-2 pt-1">
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-3 w-full" />
              <Skeleton className="h-3 w-1/2" />
            </div>
          </div>
        ))}
      </div>
    );
  }

  const count = cartCount(cart);
  const shownActive = active ?? categories[0]?.id ?? null;
  return (
    <div className="flex flex-col gap-5">
      <h1 className="sr-only">Menu</h1>
      <div className="animate-fade-up pt-1">
        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-brand-700">Order at your table</p>
        <p className="mt-1 text-balance font-display text-[1.75rem] font-semibold leading-tight tracking-[-0.02em] text-ink-900">
          What are you in the mood for?
        </p>
      </div>
      {!orderingOpen && (
        <Alert tone="info">Ordering is closed for this table (the bill has been requested). You can still view the menu.</Alert>
      )}
      <div className="sticky top-16 z-10 -mx-4 flex flex-col gap-2.5 border-b border-ink-200/70 bg-ink-50/90 px-4 pb-3 pt-2 backdrop-blur-md">
        <label htmlFor="menu-search" className="sr-only">
          Search the menu
        </label>
        <div className="relative">
          <Icon name="search" className="pointer-events-none absolute left-3.5 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-ink-500" />
          <Input
            id="menu-search"
            type="search"
            placeholder="Search dishes…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="h-12 rounded-2xl border-ink-200 pl-10 text-[15px] shadow-card"
          />
        </div>
        {!query && (
          <nav ref={railRef} aria-label="Categories" className="scroll-rail -mx-4 flex gap-2 overflow-x-auto px-4">
            {menu.categories.map((c) => {
              const on = c.id === shownActive;
              return (
                <a
                  key={c.id}
                  href={`#cat-${c.id}`}
                  data-cat={c.id}
                  aria-current={on ? "location" : undefined}
                  onClick={() => setActive(c.id)}
                  className={clsx(
                    "shrink-0 rounded-full px-4 py-2 text-sm font-semibold transition-all",
                    on
                      ? "bg-ink-900 text-white shadow-lift"
                      : "bg-white text-ink-700 shadow-xs ring-1 ring-inset ring-ink-200 hover:text-ink-900 hover:ring-ink-300",
                  )}
                >
                  {c.name}
                </a>
              );
            })}
          </nav>
        )}
      </div>

      {categories.length === 0 && (
        <EmptyState title="No dishes match your search" icon="search">
          Try another word.
        </EmptyState>
      )}

      {categories.map((c) => (
        <section key={c.id} id={`cat-${c.id}`} aria-labelledby={`h-${c.id}`} className="scroll-mt-48">
          <div className="mb-3 flex items-end justify-between gap-3 border-b border-ink-200 pb-2">
            <h2 id={`h-${c.id}`} className="font-display text-2xl font-semibold tracking-[-0.02em] text-ink-900">
              {c.name}
            </h2>
            <span aria-hidden="true" className="tabular pb-1 text-xs font-medium text-ink-500">
              {c.items.length} {c.items.length === 1 ? "dish" : "dishes"}
            </span>
          </div>
          <ul className="flex flex-col gap-3">
            {c.items.map((i) => (
              <li key={i.id}>
                <button
                  type="button"
                  onClick={() => setOpen({ item: i, category: c.name })}
                  disabled={!i.is_available}
                  className={clsx(
                    "group flex w-full gap-4 rounded-2xl border p-3.5 text-left transition-all duration-200",
                    i.is_available
                      ? "border-ink-200 bg-white shadow-card hover:-translate-y-0.5 hover:border-ink-300 hover:shadow-lift active:translate-y-0"
                      : "cursor-not-allowed border-dashed border-ink-300 bg-ink-100/60",
                  )}
                >
                  <span aria-hidden="true" className="relative shrink-0 self-start">
                    <DishTile category={c.name} image={i.image_url} muted={!i.is_available} />
                    {i.is_available && (
                      <span className="absolute -bottom-1.5 -right-1.5 inline-flex h-7 w-7 items-center justify-center rounded-full bg-ink-900 text-white shadow-lift ring-[3px] ring-white transition-colors group-hover:bg-brand-600">
                        <Icon name="plus" className="h-3.5 w-3.5" strokeWidth={2.5} />
                      </span>
                    )}
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col gap-1.5">
                    <span className="flex items-start justify-between gap-3">
                      <span className={clsx("font-semibold leading-snug tracking-[-0.01em]", i.is_available ? "text-ink-900" : "text-ink-600")}>
                        {i.name}
                      </span>
                      <span className={clsx("tabular shrink-0 font-semibold", i.is_available ? "text-ink-900" : "text-ink-600 line-through")}>
                        {formatMoney(i.price_minor, menu.currency)}
                      </span>
                    </span>
                    {i.description && <span className="line-clamp-2 text-sm leading-snug text-ink-500">{i.description}</span>}
                    {!i.is_available && (
                      <span className="inline-flex items-center gap-1.5 self-start rounded-full bg-white px-2 py-0.5 text-xs font-semibold text-red-700 ring-1 ring-inset ring-red-200">
                        <Icon name="clock" className="h-3.5 w-3.5" strokeWidth={2} />
                        Unavailable right now
                      </span>
                    )}
                    <DietaryBadges codes={i.dietary_labels} />
                    <AllergenInfo item={i} compact />
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}

      {count > 0 && (
        <>
          <div aria-hidden="true" className="h-16" />
          <div className="fixed inset-x-0 bottom-[5.75rem] z-10 mx-auto max-w-md px-4 md:bottom-[7.25rem]">
            <Link
              href={`${base}/cart`}
              className="flex h-14 animate-pop items-center justify-between gap-3 rounded-2xl bg-gradient-to-b from-brand-600 to-brand-700 pl-3 pr-5 font-semibold text-white shadow-glow ring-1 ring-white/10 transition-colors hover:from-brand-700 hover:to-brand-800"
            >
              <span className="flex items-center gap-3">
                <span aria-hidden="true" className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-brand-800">
                  <Icon name="bag" className="h-[18px] w-[18px]" />
                </span>
                <span>View order ({count})</span>
              </span>
              <span className="tabular">{formatMoney(cartEstimate(cart), menu.currency)}</span>
            </Link>
          </div>
        </>
      )}

      {open && <ItemSheet item={open.item} category={open.category} currency={menu.currency} onClose={() => setOpen(null)} />}
    </div>
  );
}
