import type { Page } from "@playwright/test";
import { expect, expectNoInjectedMarkup, expectNoHorizontalOverflow, GuestApi, loginContext, loginUI, StaffApi, test, USERS, XSS } from "./support";

/** Staff screens: login + roles, session expiry, KDS live/reconnect, floor, orders, tasks, bell. */

let staff: StaffApi;
test.beforeAll(async ({ baseURL }) => {
  staff = await StaffApi.standalone(baseURL!);
});
test.afterAll(async () => {
  await staff?.dispose();
});

async function guestOrder(baseURL: string, items: { name: string; note?: string }[], prefix = "S") {
  const table = await staff.newTable(prefix);
  const guest = await GuestApi.open(baseURL, table.token);
  const order = await guest.order(items);
  return { table, guest, order };
}

const ticketCard = (page: Page, number: string) =>
  page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: new RegExp(`^#${number}(?!\\d)`) }) });

test.describe("sign-in and access", () => {
  test("wrong password shows an error and stays on the login page", async ({ page }) => {
    await page.goto("/login");
    await expect(page.getByRole("button", { name: "Sign in" })).toBeDisabled();
    await page.getByLabel("Email").fill(USERS.server.email);
    await page.getByLabel("Password").fill("wrong-password-123");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(page).toHaveURL(/\/login/);
  });

  for (const [who, landing, heading] of [
    ["kitchen", /\/kitchen$/, /^Kitchen display$/],
    ["server", /\/staff$/, /^Floor$/],
    ["cashier", /\/staff$/, /^Floor$/],
    ["manager", /\/admin\/menu$/, /^Menu$/],
  ] as const) {
    test(`${who} lands on their home screen after sign-in`, async ({ page }) => {
      await loginUI(page, who);
      await expect(page).toHaveURL(landing);
      await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    });
  }

  test("a temporary password must be replaced before anything else", async ({ page, baseURL }) => {
    const admin = await StaffApi.standalone(baseURL!, "admin");
    const email = `qa-temp-${Date.now().toString(36)}@demo-bistro.example`;
    try {
      await admin.send("POST", "/api/v1/users", {
        email,
        display_name: "QA Temp",
        temporary_password: "Temporary-Pass-2026",
        memberships: [{ location_id: admin.locationId, roles: ["server"] }],
      });
    } finally {
      await admin.dispose();
    }
    await page.goto("/login");
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill("Temporary-Pass-2026");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/account\/password\?required=1/);
    await expect(page.getByRole("heading", { name: "Set your password" })).toBeVisible();
    // the API refuses staff screens until the password is changed: going there bounces back
    await page.goto("/staff");
    await expect(page).toHaveURL(/\/account\/password\?required=1/);
    await page.getByLabel("Temporary password").fill("Temporary-Pass-2026");
    await page.getByLabel("New password", { exact: true }).fill("My-Own-Floor-Pass-77");
    await page.getByLabel("Confirm new password").fill("My-Own-Floor-Pass-77");
    await page.getByRole("button", { name: "Save password" }).click();
    await expect(page).toHaveURL(/\/staff$/);
    await expect(page.getByRole("heading", { name: /^Floor$/ })).toBeVisible();
  });

  test("an explicit ?next= wins over the role landing, but external targets are ignored", async ({ page }) => {
    await loginUI(page, "kitchen", "/staff/orders");
    await expect(page).toHaveURL(/\/staff\/orders$/);
    await page.context().clearCookies();
    await loginUI(page, "kitchen", "/\\evil.example");
    await expect(page).toHaveURL(/localhost:\d+\/kitchen$/);
  });

  test("kitchen user: no admin navigation; admin pages show a permission message", async ({ page, context, baseURL }) => {
    await loginContext(context, baseURL!, "kitchen");
    await page.goto("/kitchen");
    const nav = page.getByRole("navigation", { name: "Main" });
    await expect(nav.getByRole("link")).toHaveText(["Orders", "Kitchen", "Menu"]);
    for (const path of ["/admin/users", "/admin/settings", "/admin/payments", "/admin/tables", "/admin/reports"]) {
      await page.goto(path);
      await expect(page.getByText("You don't have permission to view this page.")).toBeVisible();
      await expect(page.getByRole("button", { name: /New user|Save settings|New table|Record cash|Run report/ })).toHaveCount(0);
    }
    // Menu: may 86 items, but not edit or publish.
    await page.goto("/admin/menu");
    await expect(page.getByRole("button", { name: /^86 item: Craft IPA/ })).toBeVisible();
    await expect(page.getByRole("button", { name: "Publish menu" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /^Edit / })).toHaveCount(0);
    await page.goto("/staff");
    await expect(page.getByText("You don't have permission to operate tables.")).toBeVisible();
  });

  test("location manager: Users (tenant-level) is hidden; other admin screens are available", async ({ page, context, baseURL }) => {
    await loginContext(context, baseURL!, "manager");
    await page.goto("/admin/menu");
    const nav = page.getByRole("navigation", { name: "Main" });
    await expect(nav.getByRole("link", { name: "Settings" })).toBeVisible();
    await expect(nav.getByRole("link", { name: "Users" })).toHaveCount(0);
    await page.goto("/admin/users");
    await expect(page.getByText("You don't have permission to view this page.")).toBeVisible();
    await expect(page.getByRole("button", { name: "New user" })).toHaveCount(0);
  });

  test("an expired staff session redirects to sign-in and returns to the same screen", async ({ page, context, baseURL }) => {
    await loginContext(context, baseURL!, "server");
    await page.goto("/staff/tasks");
    await expect(page.getByRole("heading", { name: "Tasks" })).toBeVisible();
    await context.clearCookies();
    await page.getByRole("button", { name: "All", exact: true }).click(); // triggers a fetch → 401
    await page.waitForURL(/\/login\?next=%2Fstaff%2Ftasks/);
    await expect(page.getByText("Your session has ended. Please sign in again.")).toBeVisible();
    await page.getByLabel("Email").fill(USERS.server.email);
    await page.getByLabel("Password").fill(USERS.server.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/staff\/tasks$/);
  });

  test("sign out returns to the login page and protects staff pages", async ({ page }) => {
    await loginUI(page, "server"); // own session: signing out revokes it
    await page.goto("/staff");
    await page.getByRole("button", { name: "Sign out" }).click();
    await page.waitForURL(/\/login/);
    await page.goto("/staff/orders");
    await page.waitForURL(/\/login\?next=/);
  });
});

test.describe("kitchen display", () => {
  test("new tickets appear live; start, ready and bump; double-click sends one request", async ({ page, context, baseURL }) => {
    await loginContext(context, baseURL!, "kitchen");
    await page.goto("/kitchen");
    await expect(page.getByText("Live", { exact: true })).toBeVisible();
    const { order } = await guestOrder(baseURL!, [{ name: "Craft IPA", note: XSS }], "SK");
    const card = ticketCard(page, order.number);
    await expect(card).toBeVisible({ timeout: 15_000 }); // via SSE hint, no reload
    // XSS in special instructions is plain text on the KDS.
    await expect(card.getByText(XSS)).toBeVisible();
    await expectNoInjectedMarkup(page);

    await card.getByRole("button", { name: "Start", exact: true }).click();
    await expect(card.getByText("Preparing").first()).toBeVisible();
    const posts: string[] = [];
    page.on("request", (r) => r.method() === "POST" && r.url().includes("/kitchen/") && posts.push(r.url()));
    await card.getByRole("button", { name: "All ready" }).dblclick();
    await expect(card.getByRole("button", { name: "Bump" })).toBeVisible();
    expect(posts.filter((u) => u.endsWith("/ready"))).toHaveLength(1);
    await card.getByRole("button", { name: "Bump" }).click();
    await expect(card).toHaveCount(0);
    await page.getByRole("button", { name: "Recent" }).click();
    await expect(ticketCard(page, order.number).getByRole("button", { name: "Recall" })).toBeVisible();
  });

  test("KDS keeps working through a network drop and resyncs on reconnect", async ({ page, context, baseURL }) => {
    test.setTimeout(90_000);
    await loginContext(context, baseURL!, "kitchen");
    await page.goto("/kitchen");
    await expect(page.getByText("Live", { exact: true })).toBeVisible();
    await context.setOffline(true);
    await expect(page.getByText("Reconnecting…")).toBeVisible();
    const { order } = await guestOrder(baseURL!, [{ name: "Espresso" }], "SR");
    await context.setOffline(false);
    await expect(ticketCard(page, order.number)).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText("Live", { exact: true })).toBeVisible({ timeout: 20_000 });
  });

  test("blocked event stream: snapshot polling still delivers tickets; stream reconnects when unblocked", async ({ page, context, baseURL }) => {
    test.setTimeout(90_000);
    await loginContext(context, baseURL!, "kitchen");
    await page.route("**/realtime", (route) => route.abort("connectionreset"));
    await page.goto("/kitchen");
    await expect(page.getByText("Reconnecting…")).toBeVisible();
    const { order } = await guestOrder(baseURL!, [{ name: "Espresso" }], "SP");
    await expect(ticketCard(page, order.number)).toBeVisible({ timeout: 25_000 }); // 10 s fallback poll
    await page.unroute("**/realtime");
    await expect(page.getByText("Live", { exact: true })).toBeVisible({ timeout: 30_000 });
  });

  test("ticket API failure shows an error banner and recovers automatically", async ({ page, context, baseURL, guard }) => {
    test.setTimeout(60_000);
    guard.allow5xx(/kitchen\/tickets/);
    await loginContext(context, baseURL!, "kitchen");
    let fail = true;
    await page.route("**/kitchen/tickets?*", (route) =>
      fail ? route.fulfill({ status: 500, json: { error: { code: "INTERNAL", message: "Kitchen service error", details: [] } } }) : route.continue(),
    );
    await page.goto("/kitchen");
    await expect(page.getByRole("alert").filter({ hasText: "retrying automatically" })).toBeVisible();
    fail = false;
    await expect(page.getByRole("alert").filter({ hasText: "retrying automatically" })).toHaveCount(0, { timeout: 20_000 });
  });

  test("station filter shows only that station's tickets", async ({ page, context, baseURL }) => {
    await loginContext(context, baseURL!, "kitchen");
    const { order } = await guestOrder(baseURL!, [{ name: "Craft IPA" }, { name: "Bistro Burger" }], "SF");
    await page.goto("/kitchen");
    await expect(ticketCard(page, order.number)).toHaveCount(2);
    await page.getByRole("group", { name: "Station" }).getByRole("button", { name: "Bar" }).click();
    await expect(ticketCard(page, order.number)).toHaveCount(1);
    await expect(ticketCard(page, order.number)).toContainText("Craft IPA");
  });
});

test.describe("floor, orders, tasks, notifications", () => {
  test("orders: XSS note renders as text; serve a ready order; empty filter state", async ({ page, context, baseURL }) => {
    const { order } = await guestOrder(baseURL!, [{ name: "Espresso", note: XSS }], "SO");
    await loginContext(context, baseURL!, "server");
    await page.goto("/staff/orders");
    const card = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: new RegExp(`^#${order.number}(?!\\d)`) }) });
    await expect(card).toBeVisible();
    await expect(card.getByText(`Note: ${XSS}`)).toBeVisible();
    await expectNoInjectedMarkup(page);
    await expectNoHorizontalOverflow(page);
    await staff.readyOrder(order.number);
    await expect(card.getByRole("button", { name: "Mark served" })).toBeVisible({ timeout: 20_000 });
    await card.getByRole("button", { name: "Mark served" }).click();
    await expect(page.getByText(`Order ${order.number}: Served`)).toBeAttached();
    await page.getByRole("button", { name: "Rejected / cancelled" }).click();
    await expect(page.getByText("No orders here").or(page.getByRole("listitem").first())).toBeVisible();
  });

  test("orders: cancel requires a reason", async ({ page, context, baseURL }) => {
    const { order } = await guestOrder(baseURL!, [{ name: "Espresso" }], "SC");
    await loginContext(context, baseURL!, "manager");
    await page.goto("/staff/orders");
    const card = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: new RegExp(`^#${order.number}(?!\\d)`) }) });
    await card.getByRole("button", { name: "Cancel order" }).click();
    const dlg = page.getByRole("dialog", { name: `Cancel order #${order.number}?` });
    await dlg.getByRole("button", { name: "Cancel order" }).click();
    await expect(dlg.getByRole("alert")).toHaveText("A reason is required.");
    await dlg.getByLabel("Reason (required)").fill("Guest changed their mind");
    await dlg.getByRole("button", { name: "Cancel order" }).click();
    await expect(dlg).toBeHidden();
  });

  test("floor: assistance is shown and cleared; close session needs a reason; vacate dialog is keyboard operable", async ({ page, context, baseURL }) => {
    const table = await staff.newTable("SA");
    const guest = await GuestApi.open(baseURL!, table.token);
    await guest.post("/api/v1/customer/assistance", { reason: "order_issue" });
    await loginContext(context, baseURL!, "server");
    await page.goto("/staff");
    const card = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: `Table ${table.label}`, exact: true }) });
    await expect(card).toContainText("Assistance: Problem with order");
    await card.getByRole("button", { name: "Clear assistance" }).click();
    await expect(card).not.toContainText("Assistance:");

    await card.getByRole("button", { name: "Close session" }).click();
    const dlg = page.getByRole("dialog", { name: `Close session at table ${table.label}?` });
    await dlg.getByRole("button", { name: "Close session" }).click();
    await expect(dlg.getByRole("alert")).toHaveText("A reason is required.");
    await page.keyboard.press("Escape");
    await expect(dlg).toBeHidden();

    await card.getByRole("button", { name: "Vacate" }).focus();
    await page.keyboard.press("Enter");
    const vacate = page.getByRole("dialog", { name: `Vacate table ${table.label}?` });
    await expect(vacate).toContainText("has not finished paying");
    await vacate.getByRole("button", { name: "Vacate table" }).click();
    await expect(card).toContainText("Vacated");
    await card.getByRole("button", { name: "Start cleaning" }).click();
    await card.getByRole("button", { name: "Cleaning done" }).click();
    await expect(card).toContainText("Available");
    await guest.dispose();
  });

  test("floor: API failure shows an error state", async ({ page, context, baseURL, guard }) => {
    guard.allow5xx(/\/tables$/);
    await loginContext(context, baseURL!, "server");
    await page.route(/\/api\/v1\/locations\/[^/]+\/tables$/, (route) =>
      route.fulfill({ status: 500, json: { error: { code: "INTERNAL", message: "Tables unavailable", details: [] } } }),
    );
    await page.goto("/staff");
    await expect(page.getByRole("alert").filter({ hasText: "Tables unavailable" })).toBeVisible();
  });

  test("tasks: serve task can be claimed, started and completed", async ({ page, context, baseURL }) => {
    const { order, table } = await guestOrder(baseURL!, [{ name: "Espresso" }], "ST");
    await staff.readyOrder(order.number);
    await loginContext(context, baseURL!, "server");
    await page.goto("/staff/tasks");
    const task = page.getByRole("listitem").filter({ hasText: `Table ${table.label}` }).filter({ hasText: "Serve order" });
    await expect(task.first()).toBeVisible({ timeout: 20_000 });
    await task.first().getByRole("button", { name: "Claim" }).click();
    await expect(task.first()).toContainText("Assigned to you");
    await task.first().getByRole("button", { name: "Start" }).click();
    await task.first().getByRole("button", { name: "Complete" }).click();
    await expect(page.getByRole("listitem").filter({ hasText: `Table ${table.label}` }).filter({ hasText: "Serve order" })).toHaveCount(0);
    await page.getByRole("button", { name: "Mine" }).click();
    await expect(page.getByText("You have no tasks").or(page.getByRole("listitem").first())).toBeVisible();
  });

  test("notifications bell: opens with keyboard, mark all read clears the badge", async ({ page, context, baseURL }) => {
    await guestOrder(baseURL!, [{ name: "Espresso" }], "SN");
    await loginContext(context, baseURL!, "manager");
    await page.goto("/staff");
    const bell = page.getByRole("button", { name: /^Notifications, / });
    await expect(bell).not.toHaveAccessibleName("Notifications, 0 unread", { timeout: 20_000 });
    await bell.focus();
    await page.keyboard.press("Enter");
    const dlg = page.getByRole("dialog", { name: "Notifications" });
    await expect(dlg).toBeVisible();
    await dlg.getByRole("button", { name: "Mark all read" }).click();
    await expect(dlg.getByText(/^Unread: /)).toHaveCount(0, { timeout: 15_000 });
    await expect(dlg.getByRole("button", { name: "Mark all read" })).toBeDisabled();
    await page.keyboard.press("Escape");
    await expect(bell).toBeFocused();
    // Badge reflects the API's unread total (not just the 20 loaded rows).
    await expect(bell).toHaveAccessibleName("Notifications, 0 unread");
  });

  test("staff header fits a phone screen", async ({ page, context, baseURL }) => {
    await loginContext(context, baseURL!, "manager");
    for (const p of ["/staff", "/kitchen", "/admin/menu", "/admin/payments"]) {
      await page.goto(p);
      await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
      await expect(page.getByText("Loading…")).toHaveCount(0);
      await expectNoHorizontalOverflow(page);
    }
  });
});
