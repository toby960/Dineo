import AxeBuilder from "@axe-core/playwright";
import {
  type APIRequestContext,
  type BrowserContext,
  expect,
  type Page,
  request as pwRequest,
  test as base,
  type TestInfo,
} from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * Shared helpers for the UI QA suite (workstream E).
 *
 * Every test gets an automatic guard that fails it on:
 *  - uncaught page errors and console.error / console.warn output (React warnings included),
 *  - any unexpected 5xx from /api/* (a reachable 5xx is a backend bug).
 * Tests that deliberately simulate failures call `guard.allow(...)`.
 */

export const USERS = {
  admin: { email: "admin@demo-bistro.example", password: "DemoAdmin#2026" },
  manager: { email: "manager@demo-bistro.example", password: "DemoManager#2026" },
  kitchen: { email: "kitchen@demo-bistro.example", password: "DemoKitchen#2026" },
  server: { email: "server@demo-bistro.example", password: "DemoServer#2026" },
  cashier: { email: "cashier@demo-bistro.example", password: "DemoCashier#2026" },
} as const;
export type UserKey = keyof typeof USERS;

export const XSS = `<img src=x onerror=alert(1)>`;

const SHOTS_DIR = process.env.UI_SHOTS_DIR;

// Chrome logs every non-2xx fetch as "Failed to load resource"; the app handles those
// (404 → preview fallback, 401 → session ended …). 5xx are checked separately below.
const ALWAYS_IGNORED = [/Failed to load resource/, /net::ERR_/];

export interface Guard {
  allow: (...patterns: RegExp[]) => void;
  /** Allow 5xx responses for URLs matching the pattern (deliberately simulated by the test). */
  allow5xx: (pattern: RegExp) => void;
  attach: (page: Page) => void;
}

export const test = base.extend<{ guard: Guard }>({
  guard: [
    async ({ page, context }, use) => {
      const problems: string[] = [];
      const allowed: RegExp[] = [...ALWAYS_IGNORED];
      const allowed5xx: RegExp[] = [];
      const attached = new WeakSet<Page>();
      const attach = (p: Page) => {
        if (attached.has(p)) return;
        attached.add(p);
        p.on("pageerror", (err) => problems.push(`pageerror: ${err.message}`));
        p.on("console", (msg) => {
          if (msg.type() !== "error" && msg.type() !== "warning") return;
          const text = msg.text();
          if (allowed.some((r) => r.test(text))) return;
          problems.push(`console.${msg.type()}: ${text}`);
        });
        p.on("dialog", (d) => {
          problems.push(`unexpected dialog (${d.type()}): ${d.message()}`);
          void d.dismiss();
        });
        p.on("response", (res) => {
          const url = res.url();
          if (res.status() >= 500 && url.includes("/api/") && !allowed5xx.some((r) => r.test(url))) {
            problems.push(`HTTP ${res.status()} ${res.request().method()} ${new URL(url).pathname}`);
          }
        });
      };
      attach(page);
      context.on("page", attach);
      await use({
        allow: (...p) => allowed.push(...p),
        allow5xx: (p) => allowed5xx.push(p),
        attach,
      });
      // Messages logged before the allow() call are re-filtered here.
      const remaining = problems.filter((p) => !allowed.some((r) => r.test(p)));
      expect(remaining, "console errors / page errors / unexpected 5xx").toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };

// ---------------------------------------------------------------- axe + screenshots

export async function checkA11y(page: Page, testInfo: TestInfo, opts: { name: string; exclude?: string[] }) {
  let builder = new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"]);
  for (const sel of opts.exclude ?? []) builder = builder.exclude(sel);
  const results = await builder.analyze();
  const bad = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  const summary = bad.map((v) => `${v.impact} ${v.id}: ${v.help}\n    ${v.nodes.slice(0, 4).map((n) => n.target.join(" ")).join("\n    ")}`);
  await testInfo.attach(`axe-${opts.name}.json`, { body: JSON.stringify(results.violations, null, 2), contentType: "application/json" });
  expect.soft(summary, `axe serious/critical violations on ${opts.name}`).toEqual([]);
}

export async function shot(page: Page, testInfo: TestInfo, name: string) {
  if (!SHOTS_DIR) return;
  fs.mkdirSync(SHOTS_DIR, { recursive: true });
  await page.screenshot({ path: path.join(SHOTS_DIR, `${testInfo.project.name}-${name}.png`), fullPage: true });
}

export const isMobile = (testInfo: TestInfo) => testInfo.project.name.startsWith("mobile");

// ---------------------------------------------------------------- staff

export async function loginUI(page: Page, who: UserKey, next?: string) {
  await page.goto(next ? `/login?next=${encodeURIComponent(next)}` : "/login");
  await page.getByLabel("Email").fill(USERS[who].email);
  await page.getByLabel("Password").fill(USERS[who].password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL((u) => !u.pathname.startsWith("/login"));
}

type Cookie = Awaited<ReturnType<BrowserContext["cookies"]>>[number];
const sessionCache = new Map<string, Cookie[]>();

/**
 * One API login per role per worker, reused by every test (login is rate limited to 10/min
 * per account and client IP). Tests that revoke a session must use `loginUI` instead.
 */
export async function staffCookies(baseURL: string, who: UserKey): Promise<Cookie[]> {
  const key = `${baseURL}|${who}`;
  const cached = sessionCache.get(key);
  if (cached) return cached;
  const req = await pwRequest.newContext({ baseURL });
  let res = await req.post("/api/v1/auth/login", { data: USERS[who] });
  for (let i = 0; i < 8 && res.status() === 429; i++) {
    await new Promise((r) => setTimeout(r, 10_000));
    res = await req.post("/api/v1/auth/login", { data: USERS[who] });
  }
  expect(res.ok(), `login ${who} -> ${res.status()}`).toBeTruthy();
  const cookies = (await req.storageState()).cookies as Cookie[];
  await req.dispose();
  sessionCache.set(key, cookies);
  return cookies;
}

/** Puts a (cached) staff session into a browser context. */
export async function loginContext(context: BrowserContext, baseURL: string, who: UserKey) {
  await context.addCookies(await staffCookies(baseURL, who));
}

/** Staff API client bound to a request context that holds the staff cookies (CSRF double-submit). */
export class StaffApi {
  locationId = "";
  constructor(
    private readonly req: APIRequestContext,
    private readonly csrf: () => Promise<string | undefined>,
  ) {}

  /** Separate cookie jar, so the test's own browser context is left untouched. */
  static async standalone(baseURL: string, who: UserKey = "manager") {
    const req = await pwRequest.newContext({ baseURL, storageState: { cookies: await staffCookies(baseURL, who), origins: [] } });
    const api = new StaffApi(req, async () => (await req.storageState()).cookies.find((c) => c.name === "ss_csrf")?.value);
    await api.init();
    return api;
  }

  private async init() {
    const locs = await this.get<{ id: string }[]>("/api/v1/locations");
    this.locationId = locs[0].id;
  }

  L(p: string) {
    return `/api/v1/locations/${this.locationId}${p}`;
  }

  async get<T>(url: string): Promise<T> {
    const res = await this.req.get(url);
    expect(res.ok(), `GET ${url} -> ${res.status()} ${await res.text()}`).toBeTruthy();
    return (await res.json()) as T;
  }

  async send<T>(method: "POST" | "PATCH" | "PUT" | "DELETE", url: string, data?: unknown, headers: Record<string, string> = {}): Promise<T> {
    const csrf = await this.csrf();
    const res = await this.req.fetch(url, { method, data, headers: { ...(csrf ? { "X-CSRF-Token": csrf } : {}), ...headers } });
    expect(res.ok(), `${method} ${url} -> ${res.status()} ${await res.text()}`).toBeTruthy();
    return (res.status() === 204 ? undefined : await res.json()) as T;
  }

  async newTable(prefix = "QA"): Promise<{ id: string; label: string; qrPath: string; token: string }> {
    const label = `${prefix}${Date.now().toString(36).slice(-5)}${Math.floor(Math.random() * 90 + 10)}`.slice(0, 40);
    const t = await this.send<{ id: string; label: string }>("POST", this.L("/tables"), { label, capacity: 4 });
    const qr = await this.get<{ url: string }>(this.L(`/tables/${t.id}/qr`));
    const qrPath = new URL(qr.url).pathname;
    return { id: t.id, label: t.label, qrPath, token: qrPath.split("/").pop()! };
  }

  async menuDraft() {
    return this.get<MenuDraft>(this.L("/menu/draft"));
  }

  async itemByName(name: string) {
    const draft = await this.menuDraft();
    const item = draft.categories.flatMap((c) => c.items).find((i) => i.name === name);
    expect(item, `menu item ${name}`).toBeTruthy();
    return item!;
  }

  async setAvailability(itemId: string, isAvailable: boolean) {
    await this.send("PATCH", this.L(`/menu/items/${itemId}/availability`), { is_available: isAvailable });
  }

  async tickets(view: "active" | "recent" = "active") {
    return (await this.get<{ tickets: Ticket[] }>(this.L(`/kitchen/tickets?view=${view}`))).tickets;
  }

  /** Drives every ticket of an order to READY. */
  async readyOrder(orderNumber: string) {
    await expect.poll(async () => (await this.tickets()).filter((t) => t.order_number === orderNumber).length).toBeGreaterThan(0);
    for (const t of (await this.tickets()).filter((x) => x.order_number === orderNumber)) {
      await this.send("POST", this.L(`/kitchen/tickets/${t.id}/ready`));
    }
  }

  async orderByNumber(number: string) {
    const res = await this.get<{ items: Order[] } | Order[]>(this.L("/orders"));
    const list = Array.isArray(res) ? res : res.items;
    return list.find((o) => o.number === number)!;
  }

  async dispose() {
    await this.req.dispose();
  }
}

export interface MenuItem {
  id: string;
  name: string;
  is_available: boolean;
  category_id: string;
  price_minor: number;
  modifier_group_ids: string[];
}
export interface MenuDraft {
  categories: { id: string; name: string; items: MenuItem[] }[];
}
export interface Ticket {
  id: string;
  order_number: string;
  status: string;
  table_label: string | null;
  items: { id: string; status: string; name: string }[];
}
export interface Order {
  id: string;
  number: string;
  status: string;
}

// ---------------------------------------------------------------- guest (customer) API

export class GuestApi {
  private constructor(
    private readonly req: APIRequestContext,
    private readonly csrf: () => Promise<string | undefined>,
    private readonly owned: boolean,
  ) {}

  /** Opens (or joins) a table session from a QR token with its own cookie jar. */
  static async open(baseURL: string, token: string) {
    const req = await pwRequest.newContext({ baseURL });
    let res = await req.post(`/api/v1/tables/qr/${encodeURIComponent(token)}/sessions`);
    // QR scans are rate limited per client IP (backend bug QA-UI-B1: behind the proxy that is
    // one shared bucket), so wait out the window instead of failing.
    for (let i = 0; i < 8 && res.status() === 429; i++) {
      await new Promise((r) => setTimeout(r, 10_000));
      res = await req.post(`/api/v1/tables/qr/${encodeURIComponent(token)}/sessions`);
    }
    expect(res.ok(), `open session -> ${res.status()} ${await res.text()}`).toBeTruthy();
    return new GuestApi(req, async () => (await req.storageState()).cookies.find((c) => c.name === "ss_table_csrf")?.value, true);
  }

  /** Uses the table session a browser context already opened by visiting the QR URL. */
  static fromContext(context: BrowserContext) {
    return new GuestApi(context.request, async () => (await context.cookies()).find((c) => c.name === "ss_table_csrf")?.value, false);
  }

  async get<T>(url: string): Promise<T> {
    const res = await this.req.get(url);
    expect(res.ok(), `GET ${url} -> ${res.status()}`).toBeTruthy();
    return (await res.json()) as T;
  }

  async post<T>(url: string, data: unknown = {}, headers: Record<string, string> = {}): Promise<T> {
    const csrf = await this.csrf();
    const res = await this.req.post(url, { data, headers: { ...(csrf ? { "X-CSRF-Token": csrf } : {}), ...headers } });
    expect(res.ok(), `POST ${url} -> ${res.status()} ${await res.text()}`).toBeTruthy();
    return (await res.json()) as T;
  }

  async menu() {
    return this.get<{ currency: string; categories: { name: string; items: (MenuItem & { modifier_groups: { id: string; min_select: number; options: { id: string; name: string }[] }[] })[] }[] }>(
      "/api/v1/customer/menu",
    );
  }

  /** Submits an order of simple items (picks the first option of required groups). */
  async order(lines: { name: string; quantity?: number; note?: string }[]) {
    const menu = await this.menu();
    const all = menu.categories.flatMap((c) => c.items);
    const items = lines.map((l) => {
      const item = all.find((i) => i.name === l.name);
      expect(item, `customer menu item ${l.name}`).toBeTruthy();
      const mods = item!.modifier_groups.filter((g) => g.min_select > 0).flatMap((g) => g.options.slice(0, g.min_select).map((o) => o.id));
      return { menu_item_id: item!.id, quantity: l.quantity ?? 1, modifier_option_ids: mods, special_instructions: l.note ?? null };
    });
    return this.post<{ id: string; number: string; status: string }>("/api/v1/customer/orders", { items }, { "Idempotency-Key": crypto.randomUUID() });
  }

  async requestBill() {
    return this.post<{ id: string; total_minor: number; currency: string }>("/api/v1/customer/bill", {});
  }

  async dispose() {
    if (this.owned) await this.req.dispose();
  }
}

export function money(minor: number, currency = "USD") {
  return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(minor / 100);
}

// ---------------------------------------------------------------- QA menu fixtures

export const QA_CATEGORY = "QA Specials";
export const XSS_ITEM = `QA ${XSS}`;
export const LONG_ITEM =
  "Slow-braised heritage pork shoulder with caramelised apple, celeriac purée, crackling and a long name";
export const UNBROKEN_ITEM = "QA-Pneumonoultramicroscopicsilicovolcanoconiosis-Supercalifragilistic";

/** Creates the QA category + items (XSS, long text) once and publishes the menu. */
export async function ensureQaMenu(staff: StaffApi) {
  const draft = await staff.menuDraft();
  if (draft.categories.some((c) => c.name === QA_CATEGORY)) return;
  const cat = await staff.send<{ id: string }>("POST", staff.L("/menu/categories"), { name: QA_CATEGORY, sort: 99, is_active: true });
  const item = (name: string, description: string, price_minor: number) => ({
    category_id: cat.id,
    name,
    description,
    price_minor,
    tax_category: "standard",
    image_url: null,
    allergens: [],
    allergen_info_verified: false,
    dietary_labels: [],
    station_ids: [],
    sort: 0,
    is_active: true,
  });
  await staff.send("POST", staff.L("/menu/items"), item(XSS_ITEM, `Description ${XSS} <script>alert(2)</script>`, 500));
  await staff.send("POST", staff.L("/menu/items"), item(LONG_ITEM, "A ".repeat(400).trim(), 123456));
  await staff.send("POST", staff.L("/menu/items"), item(UNBROKEN_ITEM, "x".repeat(120), 1));
  await staff.send("POST", staff.L("/menu/publish"));
}

/** Fails if the page scrolls horizontally (layout overflow on small screens). */
export async function expectNoHorizontalOverflow(page: Page) {
  const r = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, vw: document.documentElement.clientWidth }));
  expect(r.sw, `page is ${r.sw}px wide in a ${r.vw}px viewport`).toBeLessThanOrEqual(r.vw);
}

/** Asserts the XSS payload is rendered as text and no element was injected. */
export async function expectNoInjectedMarkup(page: Page) {
  expect(await page.locator('img[src="x"]').count(), "injected <img> from user text").toBe(0);
  expect(await page.locator("script:not([src])").filter({ hasText: "alert(" }).count()).toBe(0);
}

/**
 * Opens a table QR URL in the browser. If the shared scan rate limit is hit (the UI then
 * shows "Please wait a moment" — correct behaviour), waits and uses the UI's own retry.
 */
export async function openQr(page: Page, qrPath: string, label: string) {
  test.setTimeout(Math.max(test.info().timeout, 150_000));
  await page.goto(qrPath);
  const seated = page.getByText(`Table ${label}`);
  const limited = page.getByRole("heading", { name: "Please wait a moment" });
  for (let i = 0; i < 10; i++) {
    await expect(seated.or(limited).first()).toBeVisible({ timeout: 15_000 });
    if (await seated.isVisible()) return;
    await page.waitForTimeout(10_000);
    await page.getByRole("button", { name: "Try again" }).click();
  }
  await expect(seated).toBeVisible();
}
