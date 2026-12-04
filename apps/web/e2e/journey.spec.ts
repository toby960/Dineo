import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

/**
 * Critical journey (CLAUDE.md §12.5) through the real UI against the running API + web app.
 *
 * Prerequisites: API on :8000 with all Release 1 modules, web on :3000, and the demo seed:
 *   SMARTSERVE_BOOTSTRAP_TOKEN=... uv run python scripts/seed_demo.py
 * The test picks any AVAILABLE seeded table and leaves it AVAILABLE again.
 */

const MANAGER = { email: "manager@demo-bistro.example", password: "DemoManager#2026" };

test.describe.configure({ mode: "serial" });

async function staffLogin(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(MANAGER.email);
  await page.getByLabel("Password").fill(MANAGER.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  // Managers land on the admin area (role-based landing).
  await expect(page.getByRole("heading", { level: 1, name: "Menu" })).toBeVisible();
}

interface Table {
  id: string;
  label: string;
  status: string;
  current_session: { id: string } | null;
}

async function json<T>(req: APIRequestContext, url: string): Promise<T> {
  const res = await req.get(url);
  expect(res.ok(), `${url} -> ${res.status()}`).toBeTruthy();
  return (await res.json()) as T;
}

function today(tz: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
}

test("guest orders, kitchen prepares, staff serves, guest pays, table is turned, report shows the sale", async ({
  browser,
  page,
  baseURL,
}) => {
  test.setTimeout(180_000);

  // --- staff login + seeded menu/table ---------------------------------------------------
  await staffLogin(page);
  const req = page.request; // shares the staff cookies
  const [loc] = await json<{ id: string }[]>(req, "/api/v1/locations");
  const L = (p: string) => `/api/v1/locations/${loc.id}${p}`;
  const settings = await json<{ settings: { timezone: string } }>(req, L("/settings"));
  const day = today(settings.settings.timezone);
  type Sales = { totals: { orders_count: number; net_sales_minor: number } };
  type Pay = { payments_count: number };
  const salesBefore = await json<Sales>(req, L(`/reports/sales?from=${day}&to=${day}`));
  const payBefore = await json<Pay>(req, L(`/reports/payments?from=${day}&to=${day}`));

  const tables = await json<Table[]>(req, L("/tables"));
  const table = tables.find((t) => t.status === "AVAILABLE" && /^T\d+$/.test(t.label));
  expect(table, "an AVAILABLE seeded table (run scripts/seed_demo.py)").toBeTruthy();
  const qr = await json<{ url: string }>(req, L(`/tables/${table!.id}/qr`));
  const qrPath = new URL(qr.url).pathname;

  // --- guest opens the QR URL in a separate browser context ------------------------------
  const guestCtx = await browser.newContext({ baseURL, viewport: { width: 390, height: 844 } });
  const guest = await guestCtx.newPage();
  await guest.goto(qrPath);
  await expect(guest.getByText(`Table ${table!.label}`)).toBeVisible();
  await expect(guest.getByRole("heading", { name: "Mains" })).toBeVisible();

  // Unverified allergen info is flagged, never implied safe.
  await expect(guest.getByRole("button", { name: /Truffle Fries/ })).toContainText("Allergen info not verified");

  // Burger with required doneness + an add-on.
  await guest.getByRole("button", { name: /^Bistro Burger/ }).click();
  const sheet = guest.getByRole("dialog", { name: "Bistro Burger" });
  await sheet.getByRole("button", { name: /^Add ·/ }).click(); // required group not chosen yet
  await expect(sheet.getByRole("alert")).toContainText("Please choose an option for Doneness");
  await sheet.getByLabel("Medium rare").check();
  await sheet.getByLabel("Aged cheddar").check();
  await sheet.getByLabel(/Special instructions/).fill("No pickles please");
  await sheet.getByRole("button", { name: /^Add ·/ }).click();
  await expect(sheet).toBeHidden();

  await guest.getByRole("button", { name: /^House Lemonade/ }).click();
  await guest.getByRole("dialog", { name: "House Lemonade" }).getByRole("button", { name: /^Add ·/ }).click();

  await guest.getByRole("link", { name: /View order \(2\)/ }).click();
  await expect(guest.getByRole("heading", { name: "Your order" })).toBeVisible();
  // Double-click must not create two orders.
  await guest.getByRole("button", { name: "Send order to kitchen" }).dblclick();
  await expect(guest.getByText(/has been sent to the kitchen/)).toBeVisible();
  const orderHeading = guest.getByRole("heading", { name: /^Order #/ });
  await expect(orderHeading).toHaveCount(1);

  const seated = (await json<Table[]>(req, L("/tables"))).find((t) => t.id === table!.id)!;
  const sessionId = seated.current_session!.id;
  const orders = await json<{ items: { id: string; number: string }[] }>(req, L(`/orders?table_session_id=${sessionId}`));
  expect(orders.items).toHaveLength(1);
  const orderNumber = orders.items[0].number;

  // --- kitchen marks everything ready (burger on Grill, lemonade on Bar) -----------------
  await page.goto("/kitchen");
  await expect(page.getByRole("heading", { name: "Kitchen" }).first()).toBeVisible();
  const ticket = page.locator("li").filter({ has: page.getByRole("heading", { name: new RegExp(`#${orderNumber}\\s*Table ${table!.label}`) }) });
  await expect(ticket.first()).toBeVisible();
  await expect(ticket.filter({ hasText: "No pickles please" }).first()).toBeVisible();
  const ticketCount = await ticket.count();
  expect(ticketCount).toBeGreaterThanOrEqual(2);
  for (let i = 0; i < ticketCount; i++) {
    await ticket.nth(i).getByRole("button", { name: "All ready" }).click();
    await expect(ticket.nth(i).getByRole("button", { name: "Bump" })).toBeVisible();
  }

  // Guest sees READY live.
  await expect(guest.getByRole("heading", { name: `Order #${orderNumber}` }).locator("..")).toContainText("Ready");

  // --- staff marks the order served ----------------------------------------------------
  await page.goto("/staff/orders");
  const orderCard = page.locator("li").filter({ has: page.getByRole("heading", { name: new RegExp(`#${orderNumber}`) }) }).first();
  await orderCard.getByRole("button", { name: "Mark served" }).click();
  await expect(page.getByText(`Order ${orderNumber}: Served`)).toBeVisible();

  // --- guest requests the bill, tips and pays through the fake provider -----------------
  await guest.getByRole("link", { name: "Bill" }).click();
  await guest.getByRole("button", { name: "Request bill" }).click();
  await guest.getByRole("dialog", { name: "Request the bill?" }).getByRole("button", { name: "Request bill" }).click();
  await expect(guest.getByRole("heading", { name: "Your bill" })).toBeVisible();
  await guest.getByRole("button", { name: "15%" }).click();
  await guest.getByRole("button", { name: /^Pay / }).click();

  await guest.waitForURL(/\/fake-pay\//);
  await expect(guest.getByText("TEST PAYMENT PROVIDER")).toBeVisible();
  await guest.getByRole("button", { name: "Approve" }).click();

  await guest.waitForURL(/\/payment\//);
  // A redirect is not proof: the page confirms only once the API says SUCCEEDED.
  await expect(guest.getByRole("heading", { name: "Payment confirmed" })).toBeVisible({ timeout: 30_000 });

  // --- staff clears and cleans the table -----------------------------------------------
  await page.goto("/staff");
  const card = page.locator("li").filter({ has: page.getByRole("heading", { name: `Table ${table!.label}`, exact: true }) });
  await expect(card).toContainText("Paid – clear table", { timeout: 20_000 });
  await card.getByRole("button", { name: "Vacate" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Vacate table" }).click();
  await card.getByRole("button", { name: "Start cleaning" }).click();
  await card.getByRole("button", { name: "Cleaning done" }).click();
  await expect(card).toContainText("Available", { timeout: 20_000 });

  // Guest's session has ended; they get the thank-you state.
  await guest.reload();
  await expect(guest.getByRole("heading", { name: /Thank you/ })).toBeVisible();
  await guestCtx.close();

  // --- manager report shows the sale ---------------------------------------------------
  let salesAfter = salesBefore;
  await expect
    .poll(async () => {
      salesAfter = await json<Sales>(req, L(`/reports/sales?from=${day}&to=${day}`));
      return salesAfter.totals.orders_count;
    })
    .toBe(salesBefore.totals.orders_count + 1);
  await expect.poll(async () => (await json<Pay>(req, L(`/reports/payments?from=${day}&to=${day}`))).payments_count).toBe(
    payBefore.payments_count + 1,
  );
  await page.goto("/admin/reports");
  const net = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(salesAfter.totals.net_sales_minor / 100);
  await expect(page.getByText(net).first()).toBeVisible();
});

test("unknown QR code shows a friendly message", async ({ page }) => {
  await page.goto("/t/not-a-real-token-0000000000000000000000000");
  await expect(page.getByRole("heading", { name: /don't recognise this table code/ })).toBeVisible();
});
