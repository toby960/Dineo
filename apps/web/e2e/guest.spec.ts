import type { Page } from "@playwright/test";
import {
  ensureQaMenu,
  expect,
  expectNoHorizontalOverflow,
  expectNoInjectedMarkup,
  GuestApi,
  LONG_ITEM,
  money,
  openQr,
  StaffApi,
  test,
  UNBROKEN_ITEM,
  XSS,
  XSS_ITEM,
} from "./support";

/** Guest (QR) screens: states, failures, idempotency, live updates, XSS and overflow. */

let staff: StaffApi;

test.beforeAll(async ({ baseURL }) => {
  staff = await StaffApi.standalone(baseURL!);
  await ensureQaMenu(staff);
});
test.afterAll(async () => {
  await staff?.dispose();
});

async function seat(page: Page, prefix = "G") {
  const table = await staff.newTable(prefix);
  await openQr(page, table.qrPath, table.label);
  await expect(page.getByRole("heading", { name: "Drinks" })).toBeVisible();
  return table;
}

async function addSimple(page: Page, name: RegExp | string, note?: string) {
  await page.getByRole("button", { name: typeof name === "string" ? new RegExp(`^${escapeRe(name)}`) : name }).click();
  const sheet = page.getByRole("dialog");
  if (note) await sheet.getByLabel(/Special instructions/).fill(note);
  await sheet.getByRole("button", { name: /^Add ·/ }).click();
  await expect(sheet).toBeHidden();
}

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

test.describe("menu and item sheet", () => {
  test("loading state, then menu; search with no results shows an empty state", async ({ page }) => {
    const table = await staff.newTable("GL");
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    await page.route("**/api/v1/customer/menu", async (route) => {
      await gate;
      await route.continue();
    });
    await page.goto(table.qrPath);
    await expect(page.getByRole("status", { name: "Loading" })).toBeVisible();
    release();
    await expect(page.getByRole("heading", { name: "Mains" })).toBeVisible();
    await page.getByLabel("Search the menu").fill("zzzz-nothing");
    await expect(page.getByText("No dishes match your search")).toBeVisible();
    await page.getByLabel("Search the menu").fill("lemon");
    await expect(page.getByRole("button", { name: /^House Lemonade/ })).toBeVisible();
    await expect(page.getByRole("button", { name: /^Bistro Burger/ })).toHaveCount(0);
  });

  test("menu API 5xx shows a friendly error and recovers on retry", async ({ page, guard }) => {
    guard.allow5xx(/customer\/menu/);
    const table = await staff.newTable("GE");
    let fail = true;
    await page.route("**/api/v1/customer/menu", (route) =>
      fail ? route.fulfill({ status: 503, json: { error: { code: "UNAVAILABLE", message: "down", details: [] } } }) : route.continue(),
    );
    await page.goto(table.qrPath);
    await expect(page.getByText(/Something went wrong/)).toBeVisible();
    fail = false;
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByRole("heading", { name: "Mains" })).toBeVisible();
  });

  test("opening the table while offline shows a connection problem with retry", async ({ page }) => {
    const table = await staff.newTable("GO");
    await page.route("**/api/v1/tables/qr/**", (route) => route.abort("internetdisconnected"));
    await page.goto(table.qrPath);
    await expect(page.getByRole("heading", { name: "Connection problem" })).toBeVisible();
    await page.unroute("**/api/v1/tables/qr/**");
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByText(`Table ${table.label}`)).toBeVisible();
  });

  test("unknown and rotated (expired) QR codes are refused with a friendly message", async ({ page }) => {
    await page.goto("/t/not-a-real-token-000000000000000000000000000");
    await expect(page.getByRole("heading", { name: /don't recognise this table code/ })).toBeVisible();
    await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();

    const table = await staff.newTable("GR");
    await staff.send("POST", staff.L(`/tables/${table.id}/qr/rotate`));
    await page.goto(table.qrPath);
    await expect(page.getByRole("heading", { name: /don't recognise this table code/ })).toBeVisible();
  });

  test("item sheet: required modifier validation, keyboard operable, focus returns to the item", async ({ page }) => {
    await seat(page);
    const burger = page.getByRole("button", { name: /^Bistro Burger/ });
    await burger.focus();
    await page.keyboard.press("Enter");
    const sheet = page.getByRole("dialog", { name: "Bistro Burger" });
    await expect(sheet).toBeVisible();
    // Focus is inside the dialog (native modal focus trap).
    await expect.poll(() => page.evaluate(() => !!document.activeElement?.closest("dialog"))).toBe(true);
    await sheet.getByRole("button", { name: /^Add ·/ }).click();
    await expect(sheet.getByRole("alert")).toContainText("Please choose an option for Doneness");
    // Price estimate follows modifiers and quantity.
    await sheet.getByLabel("Medium", { exact: true }).check();
    await sheet.getByLabel("Smoked bacon").check();
    await expect(sheet.getByRole("button", { name: /^Add ·/ })).toHaveText(`Add · ${money(1895 + 250)}`);
    await sheet.getByRole("button", { name: "Increase quantity" }).click();
    await expect(sheet.getByRole("button", { name: /^Add ·/ })).toHaveText(`Add · ${money((1895 + 250) * 2)}`);
    await page.keyboard.press("Escape");
    await expect(sheet).toBeHidden();
    await expect(burger).toBeFocused();
  });

  test("unavailable (86) items are shown but cannot be ordered", async ({ page }) => {
    const ipa = await staff.itemByName("Craft IPA");
    await staff.setAvailability(ipa.id, false);
    try {
      await seat(page);
      const btn = page.getByRole("button", { name: /^Craft IPA/ });
      await expect(btn).toBeDisabled();
      await expect(btn).toContainText("Unavailable right now");
    } finally {
      await staff.setAvailability(ipa.id, true);
    }
  });

  test("XSS in menu data and special instructions renders as text; long text does not overflow", async ({ page }) => {
    await seat(page, "GX");
    await expect(page.getByRole("button", { name: new RegExp(`^${escapeRe(XSS_ITEM)}`) })).toBeVisible();
    await expect(page.getByText(`Description ${XSS}`, { exact: false })).toBeVisible();
    await expect(page.getByText(LONG_ITEM)).toBeVisible();
    await expectNoInjectedMarkup(page);
    await expectNoHorizontalOverflow(page);

    await addSimple(page, XSS_ITEM, XSS);
    await addSimple(page, UNBROKEN_ITEM, "y".repeat(200));
    await addSimple(page, LONG_ITEM);
    await page.getByRole("link", { name: /^Cart/ }).click();
    await expect(page.getByText(`“${XSS}”`)).toBeVisible();
    await expectNoInjectedMarkup(page);
    await expectNoHorizontalOverflow(page);
    // $1,234.56 — thousands separator and two decimals.
    await expect(page.getByText(money(123456)).first()).toBeVisible();

    await page.getByRole("button", { name: "Send order to kitchen" }).click();
    await expect(page.getByRole("heading", { name: /^Order #/ })).toBeVisible();
    await expect(page.getByText(XSS_ITEM, { exact: false }).first()).toBeVisible();
    await expectNoInjectedMarkup(page);
    await expectNoHorizontalOverflow(page);

    await page.getByRole("link", { name: "Bill" }).click();
    await expect(page.getByRole("heading", { name: "Bill preview" })).toBeVisible();
    await expectNoInjectedMarkup(page);
    await expectNoHorizontalOverflow(page);
  });
});

test.describe("cart and order submission", () => {
  test("empty cart state links back to the menu", async ({ page }) => {
    const table = await seat(page);
    await page.getByRole("link", { name: /^Cart/ }).click();
    await expect(page.getByText("Your cart is empty")).toBeVisible();
    await page.getByRole("link", { name: "Browse the menu" }).click();
    await expect(page).toHaveURL(new RegExp(`${table.token}$`));
  });

  test("double-click on submit sends one request and creates one order", async ({ page }) => {
    await seat(page);
    await addSimple(page, "House Lemonade");
    await page.getByRole("link", { name: /^Cart/ }).click();
    const posts: string[] = [];
    page.on("request", (r) => {
      if (r.method() === "POST" && r.url().endsWith("/api/v1/customer/orders")) posts.push(r.headers()["idempotency-key"]);
    });
    // Slow the response so a second tap lands while the first is in flight.
    await page.route("**/api/v1/customer/orders", async (route) => {
      await new Promise((r) => setTimeout(r, 800));
      await route.continue();
    });
    await page.getByRole("button", { name: "Send order to kitchen" }).dblclick();
    await expect(page.getByRole("heading", { name: /^Order #/ })).toHaveCount(1);
    expect(posts).toHaveLength(1);
    const orders = await GuestApi.fromContext(page.context()).get<{ items: unknown[] }>("/api/v1/customer/orders");
    expect(orders.items).toHaveLength(1);
  });

  test("a retry after a network failure reuses the same idempotency key (no duplicate order)", async ({ page }) => {
    await seat(page);
    await addSimple(page, "Espresso");
    await page.getByRole("link", { name: /^Cart/ }).click();
    const keys: string[] = [];
    let first = true;
    await page.route("**/api/v1/customer/orders", async (route) => {
      if (route.request().method() !== "POST") return route.continue();
      keys.push(route.request().headers()["idempotency-key"]);
      if (first) {
        first = false;
        // The server accepted the order but the response was lost (timeout).
        await route.fetch();
        return route.abort("timedout");
      }
      return route.continue();
    });
    await page.getByRole("button", { name: "Send order to kitchen" }).click();
    await expect(page.getByText("Connection problem")).toBeVisible();
    await page.getByRole("button", { name: "Retry sending order" }).click();
    await expect(page.getByRole("heading", { name: /^Order #/ })).toHaveCount(1);
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
    const orders = await GuestApi.fromContext(page.context()).get<{ items: unknown[] }>("/api/v1/customer/orders");
    expect(orders.items).toHaveLength(1);
  });

  test("an item 86'd after it was added is flagged on submit and can be removed", async ({ page }) => {
    await seat(page);
    await addSimple(page, "Craft IPA");
    await addSimple(page, "Espresso");
    const ipa = await staff.itemByName("Craft IPA");
    await staff.setAvailability(ipa.id, false);
    try {
      await page.getByRole("link", { name: /^Cart/ }).click();
      await page.getByRole("button", { name: "Send order to kitchen" }).click();
      await expect(page.getByText("Some items just sold out")).toBeVisible();
      const line = page.getByRole("listitem").filter({ hasText: "Craft IPA" });
      await expect(line).toContainText("No longer available");
      await page.getByRole("button", { name: "Remove unavailable items" }).click();
      await expect(page.getByRole("listitem").filter({ hasText: "Craft IPA" })).toHaveCount(0);
      await page.getByRole("button", { name: "Send order to kitchen" }).click();
      await expect(page.getByRole("heading", { name: /^Order #/ })).toBeVisible();
    } finally {
      await staff.setAvailability(ipa.id, true);
    }
  });

  test("server 5xx on submit keeps the cart and offers a retry", async ({ page, guard }) => {
    guard.allow5xx(/customer\/orders/);
    await seat(page);
    await addSimple(page, "Espresso");
    await page.getByRole("link", { name: /^Cart/ }).click();
    await page.route("**/api/v1/customer/orders", (route) =>
      route.request().method() === "POST"
        ? route.fulfill({ status: 500, json: { error: { code: "INTERNAL", message: "boom", details: [] } } })
        : route.continue(),
    );
    await page.getByRole("button", { name: "Send order to kitchen" }).click();
    await expect(page.getByRole("alert").or(page.getByRole("status")).filter({ hasText: "Something went wrong" })).toBeVisible();
    await expect(page.getByText("Espresso")).toBeVisible();
    await expect(page.getByRole("button", { name: "Retry sending order" })).toBeVisible();
  });
});

test.describe("order tracking", () => {
  test("status updates live, and recovers after the connection drops", async ({ page, context }) => {
    test.setTimeout(90_000);
    await seat(page, "GS");
    const guest = GuestApi.fromContext(context);
    const order = await guest.order([{ name: "Espresso" }]);
    await page.getByRole("link", { name: "My orders" }).click();
    const card = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: `Order #${order.number}` }) });
    await expect(card).toBeVisible();
    await expect(page.getByText("Live", { exact: true })).toBeVisible();

    await context.setOffline(true);
    await expect(page.getByText("Reconnecting…")).toBeVisible({ timeout: 20_000 });
    await staff.readyOrder(order.number);
    await context.setOffline(false);
    await expect(card.getByText("Ready", { exact: true }).first()).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("Live", { exact: true })).toBeVisible({ timeout: 20_000 });
    // Status changes are announced politely.
    await expect(page.locator("ul[aria-live=polite]")).toHaveCount(1);
  });

  test("guest can cancel a just-submitted order with confirmation", async ({ page, context }) => {
    await seat(page);
    const settings = await staff.get<{ settings: { order_acceptance: string } }>(staff.L("/settings"));
    test.skip(settings.settings.order_acceptance !== "auto", "depends on seeded auto-acceptance");
    const order = await GuestApi.fromContext(context).order([{ name: "Espresso" }]);
    await page.getByRole("link", { name: "My orders" }).click();
    await page.getByRole("button", { name: "Cancel order" }).click();
    const dlg = page.getByRole("dialog", { name: `Cancel order #${order.number}?` });
    await dlg.getByRole("button", { name: "Cancel order" }).click();
    await expect(page.getByRole("listitem").filter({ hasText: `Order #${order.number}` }).getByText("Cancelled").first()).toBeVisible();
  });

  test("call staff shows confirmation and flags the table on the floor", async ({ page }) => {
    const table = await seat(page);
    await page.getByRole("button", { name: "Call staff" }).click();
    const dlg = page.getByRole("dialog", { name: "Call a member of staff" });
    await dlg.getByLabel("Allergy question").check();
    await dlg.getByRole("button", { name: "Call staff" }).click();
    await expect(dlg.getByText(/on the way|already let the team know/)).toBeVisible();
    const tables = await staff.get<{ id: string; assistance_requested: boolean; assistance_reason: string }[]>(staff.L("/tables"));
    const t = tables.find((x) => x.id === table.id)!;
    expect(t.assistance_requested).toBe(true);
    expect(t.assistance_reason).toBe("allergy_question");
  });
});

test.describe("bill and payment", () => {
  async function toBill(page: Page, items = [{ name: "Bistro Burger" }, { name: "House Lemonade" }]) {
    const table = await seat(page, "GB");
    const guest = GuestApi.fromContext(page.context());
    await guest.order(items);
    await page.getByRole("link", { name: "Bill" }).click();
    await page.getByRole("button", { name: "Request bill" }).click();
    await page.getByRole("dialog", { name: "Request the bill?" }).getByRole("button", { name: "Request bill" }).click();
    await expect(page.getByRole("heading", { name: "Your bill" })).toBeVisible();
    const bill = await guest.get<{ id: string; total_minor: number; currency: string }>("/api/v1/customer/bill");
    return { table, guest, bill };
  }

  test("bill preview with nothing ordered says there is nothing to pay", async ({ page }) => {
    await seat(page);
    await page.getByRole("link", { name: "Bill" }).click();
    await expect(page.getByText(/Nothing to pay yet/)).toBeVisible();
  });

  test("bill money formatting, equal split shares sum to the total, custom tip validation", async ({ page }) => {
    const { bill } = await toBill(page);
    await expect(page.getByRole("definition").filter({ hasText: money(bill.total_minor) }).first()).toBeVisible();
    await expect(page.getByRole("button", { name: `Full balance (${money(bill.total_minor)})` })).toBeVisible();

    await page.getByRole("button", { name: "Split equally" }).click();
    await expect(page.getByRole("button", { name: /^Pay / })).toBeDisabled();
    await page.getByLabel("Number of people").fill("3");
    await page.getByRole("button", { name: "Split bill" }).click();
    const shares = page.getByRole("radio");
    await expect(shares).toHaveCount(3);
    const amounts = await page.locator("fieldset label").allInnerTexts();
    const sum = amounts.map((t) => Math.round(Number(t.split("$")[1].replace(/,/g, "")) * 100)).reduce((a, b) => a + b, 0);
    expect(sum).toBe(bill.total_minor);

    await page.getByRole("button", { name: /^Full balance/ }).click();
    await page.getByRole("button", { name: "Custom" }).click();
    await page.getByLabel("Tip amount").fill("abc");
    await expect(page.getByText(/Enter an amount up to/)).toBeVisible();
    await expect(page.getByRole("button", { name: /^Pay / })).toBeDisabled();
    await page.getByLabel("Tip amount").fill("2.50");
    await expect(page.getByRole("button", { name: /^Pay / })).toHaveText(`Pay ${money(bill.total_minor + 250)}`);
  });

  test("double-click on Pay creates one payment; declined payment is not shown as paid", async ({ page }) => {
    await toBill(page);
    const keys: string[] = [];
    page.on("request", (r) => {
      if (r.method() === "POST" && r.url().endsWith("/api/v1/customer/payments")) keys.push(r.headers()["idempotency-key"]);
    });
    await page.route("**/api/v1/customer/payments", async (route) => {
      if (route.request().method() === "POST") await new Promise((r) => setTimeout(r, 600));
      await route.continue();
    });
    await page.getByRole("button", { name: /^Pay / }).dblclick();
    await page.waitForURL(/\/fake-pay\//);
    expect(keys).toHaveLength(1);
    await page.getByRole("button", { name: "Decline" }).click();
    await page.waitForURL(/\/payment\//);
    await expect(page.getByRole("heading", { name: "Payment not completed" })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText(/You have not been charged/)).toBeVisible();
    await page.getByRole("link", { name: "Back to bill" }).click();
    await expect(page.getByRole("heading", { name: "Your bill" })).toBeVisible();
    await expect(page.getByRole("button", { name: /^Pay / })).toBeEnabled();
  });

  test("payment retry after a lost response reuses the idempotency key", async ({ page }) => {
    await toBill(page);
    const keys: string[] = [];
    let first = true;
    await page.route("**/api/v1/customer/payments", async (route) => {
      if (route.request().method() !== "POST") return route.continue();
      keys.push(route.request().headers()["idempotency-key"]);
      if (first) {
        first = false;
        await route.fetch();
        return route.abort("timedout");
      }
      return route.continue();
    });
    await page.getByRole("button", { name: /^Pay / }).click();
    await expect(page.getByText("Connection problem")).toBeVisible();
    await page.getByRole("button", { name: /^Pay / }).click();
    await page.waitForURL(/\/fake-pay\//);
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
  });

  test("provider outage is shown as 'not charged', never as success", async ({ page, guard }) => {
    guard.allow5xx(/customer\/payments/);
    await toBill(page);
    await page.route("**/api/v1/customer/payments", (route) =>
      route.request().method() === "POST"
        ? route.fulfill({ status: 503, json: { error: { code: "PROVIDER_UNAVAILABLE", message: "provider down", details: [] } } })
        : route.continue(),
    );
    await page.getByRole("button", { name: /^Pay / }).click();
    const alert = page.getByRole("alert").filter({ hasText: "Online payment unavailable" });
    await expect(alert).toContainText("You have not been charged");
    await expect(page).not.toHaveURL(/\/payment\//);
  });

  test("returning to the status page without a verified webhook does not show paid", async ({ page }) => {
    const { guest, bill, table } = await toBill(page);
    const p = await guest.post<{ payment_id: string }>(
      "/api/v1/customer/payments",
      { bill_id: bill.id, amount_minor: bill.total_minor, tip_minor: 0 },
      { "Idempotency-Key": crypto.randomUUID() },
    );
    await page.goto(`/t/${table.token}/payment/${p.payment_id}`);
    await expect(page.getByRole("heading", { name: "Confirming payment…" })).toBeVisible();
    await page.waitForTimeout(3000);
    await expect(page.getByRole("heading", { name: "Payment confirmed" })).toHaveCount(0);
  });

  test("an expired guest session on the bill page tells the guest to rescan", async ({ page }) => {
    await seat(page);
    await page.route("**/api/v1/customer/**", (route) =>
      route.fulfill({ status: 401, json: { error: { code: "TOKEN_EXPIRED", message: "expired", details: [] } } }),
    );
    await page.getByRole("link", { name: "Bill" }).click();
    await expect(page.getByText(/Your table session has ended/).first()).toBeVisible();
  });
});
