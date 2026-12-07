import { checkA11y, expect, GuestApi, isMobile, loginContext, openQr, shot, StaffApi, test } from "./support";

/**
 * Every screen on desktop and mobile: renders, has no serious/critical axe violations,
 * logs no console errors (guard fixture), and is screenshotted when UI_SHOTS_DIR is set.
 */


test("guest screens: menu, item sheet, cart, orders, bill, fake provider, payment status", async ({ page, context, baseURL }, testInfo) => {
  test.setTimeout(120_000);
  const staff = await StaffApi.standalone(baseURL!);
  const table = await staff.newTable("SCR");

  await openQr(page, table.qrPath, table.label);
  await expect(page.getByRole("heading", { name: "Mains" })).toBeVisible();
  await checkA11y(page, testInfo, { name: "guest-menu" });
  await shot(page, testInfo, "guest-menu");

  await page.getByRole("button", { name: /^Bistro Burger/ }).click();
  const sheet = page.getByRole("dialog", { name: "Bistro Burger" });
  await expect(sheet).toBeVisible();
  await checkA11y(page, testInfo, { name: "guest-item-sheet" });
  await shot(page, testInfo, "guest-item-sheet");
  await sheet.getByLabel("Medium rare").check();
  await sheet.getByRole("button", { name: /^Add ·/ }).click();
  await expect(sheet).toBeHidden();

  await page.getByRole("button", { name: "Call staff" }).click();
  await expect(page.getByRole("dialog", { name: "Call a member of staff" })).toBeVisible();
  await checkA11y(page, testInfo, { name: "guest-call-staff" });
  await page.keyboard.press("Escape");

  await page.getByRole("link", { name: /^Cart/ }).click();
  await expect(page.getByRole("heading", { name: "Your order" })).toBeVisible();
  await checkA11y(page, testInfo, { name: "guest-cart" });
  await shot(page, testInfo, "guest-cart");

  await page.getByRole("button", { name: "Send order to kitchen" }).click();
  await expect(page.getByText(/has been sent to the kitchen/)).toBeVisible();
  await expect(page.getByRole("heading", { name: /^Order #/ })).toBeVisible();
  await checkA11y(page, testInfo, { name: "guest-orders" });
  await shot(page, testInfo, "guest-orders");

  // Empty cart state
  await page.getByRole("link", { name: /^Cart/ }).click();
  await expect(page.getByText("Your cart is empty")).toBeVisible();
  await checkA11y(page, testInfo, { name: "guest-cart-empty" });
  await shot(page, testInfo, "guest-cart-empty");

  await page.getByRole("link", { name: "Bill" }).click();
  await expect(page.getByRole("heading", { name: "Bill preview" })).toBeVisible();
  await checkA11y(page, testInfo, { name: "guest-bill-preview" });
  await shot(page, testInfo, "guest-bill-preview");

  await page.getByRole("button", { name: "Request bill" }).click();
  await page.getByRole("dialog", { name: "Request the bill?" }).getByRole("button", { name: "Request bill" }).click();
  await expect(page.getByRole("heading", { name: "Your bill" })).toBeVisible();
  await page.getByRole("button", { name: "Split equally" }).click();
  await checkA11y(page, testInfo, { name: "guest-bill" });
  await shot(page, testInfo, "guest-bill");
  await page.getByRole("button", { name: /^Full balance/ }).click();

  await page.getByRole("button", { name: /^Pay / }).click();
  await page.waitForURL(/\/fake-pay\//);
  await expect(page.getByText("TEST PAYMENT PROVIDER")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve" })).toBeVisible();
  await checkA11y(page, testInfo, { name: "fake-pay" });
  await shot(page, testInfo, "fake-pay");
  await page.getByRole("button", { name: "Approve" }).click();

  await page.waitForURL(/\/payment\//);
  await expect(page.getByRole("heading", { name: "Payment confirmed" })).toBeVisible({ timeout: 30_000 });
  await checkA11y(page, testInfo, { name: "guest-payment" });
  await shot(page, testInfo, "guest-payment");

  // Session ended (staff vacates): thank-you screen.
  await staff.send("POST", staff.L(`/tables/${table.id}/vacate`), {});
  await page.goto(table.qrPath);
  await expect(page.getByRole("heading", { name: /Thank you/ })).toBeVisible();
  await checkA11y(page, testInfo, { name: "guest-ended" });
  await shot(page, testInfo, "guest-ended");
  void context;
  await staff.dispose();
});

test("invalid QR screen", async ({ page }, testInfo) => {
  await page.goto("/t/not-a-real-token-000000000000000000000000000");
  await expect(page.getByRole("heading", { name: /don't recognise this table code/ })).toBeVisible();
  await checkA11y(page, testInfo, { name: "guest-invalid-qr" });
  await shot(page, testInfo, "guest-invalid-qr");
});

test("home and login screens", async ({ page }, testInfo) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "SmartServe" })).toBeVisible();
  // Regression (UI-01): Tailwind must be compiled into the build — the brand button is orange.
  // Styles shipped (UI-01): the call to action carries the brand gradient, not the browser default.
  await expect(page.getByRole("link", { name: "Staff sign in" })).toHaveCSS("background-image", /linear-gradient/);
  await checkA11y(page, testInfo, { name: "home" });
  await page.goto("/login");
  await expect(page.getByRole("heading", { name: "Staff sign in" })).toBeVisible();
  await checkA11y(page, testInfo, { name: "login" });
  await shot(page, testInfo, "login");
});

const STAFF_SCREENS: { path: string; heading: RegExp; name: string }[] = [
  { path: "/staff", heading: /^Floor$/, name: "staff-floor" },
  { path: "/staff/orders", heading: /^Orders$/, name: "staff-orders" },
  { path: "/staff/tasks", heading: /^Tasks$/, name: "staff-tasks" },
  { path: "/kitchen", heading: /^Kitchen display$/, name: "kitchen" },
  { path: "/admin/menu", heading: /^Menu$/, name: "admin-menu" },
  { path: "/admin/tables", heading: /^Tables & QR codes$/, name: "admin-tables" },
  { path: "/admin/settings", heading: /^Settings$/, name: "admin-settings" },
  { path: "/admin/users", heading: /^Users$/, name: "admin-users" },
  { path: "/admin/payments", heading: /^Payments$/, name: "admin-payments" },
  { path: "/admin/reports", heading: /^Reports$/, name: "admin-reports" },
];

test("staff and admin screens (admin)", async ({ page, context, baseURL }, testInfo) => {
  test.setTimeout(120_000);
  // Some live data so KDS, orders and tasks are not empty.
  const staff = await StaffApi.standalone(baseURL!);
  const table = await staff.newTable("SCS");
  const guest = await GuestApi.open(baseURL!, table.token);
  await guest.order([{ name: "Bistro Burger", note: "Extra napkins" }, { name: "House Lemonade" }]);
  await guest.post("/api/v1/customer/assistance", { reason: "help" });

  await loginContext(context, baseURL!, "admin");
  for (const s of STAFF_SCREENS) {
    await page.goto(s.path);
    await expect(page.getByRole("heading", { level: 1, name: s.heading })).toBeVisible();
    await expect(page.getByText("Loading…")).toHaveCount(0);
    await checkA11y(page, testInfo, { name: s.name });
    await shot(page, testInfo, s.name);
  }

  // Notifications bell dialog
  await page.goto("/staff");
  await page.getByRole("button", { name: /^Notifications/ }).click();
  await expect(page.getByRole("dialog", { name: "Notifications" })).toBeVisible();
  await checkA11y(page, testInfo, { name: "notifications" });
  await shot(page, testInfo, "notifications");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Notifications" })).toBeHidden();

  // Admin dialogs
  await page.goto("/admin/menu");
  await page.getByRole("button", { name: "Add item" }).first().click();
  await expect(page.getByRole("dialog", { name: "New menu item" })).toBeVisible();
  await checkA11y(page, testInfo, { name: "admin-item-form" });
  await shot(page, testInfo, "admin-item-form");
  await page.keyboard.press("Escape");

  await page.goto("/admin/tables");
  await page.getByRole("button", { name: "QR code" }).first().click();
  await expect(page.getByRole("dialog", { name: /^QR code/ })).toBeVisible();
  await checkA11y(page, testInfo, { name: "admin-qr" });
  await shot(page, testInfo, "admin-qr");
  await page.keyboard.press("Escape");

  await page.goto("/admin/users");
  await page.getByRole("button", { name: "New user" }).click();
  await expect(page.getByRole("dialog", { name: "New user" })).toBeVisible();
  await checkA11y(page, testInfo, { name: "admin-user-form" });
  await page.keyboard.press("Escape");

  await page.goto("/admin/payments");
  await page.getByRole("button", { name: "Record cash / terminal payment" }).click();
  await expect(page.getByRole("dialog", { name: /Record cash/ })).toBeVisible();
  await checkA11y(page, testInfo, { name: "admin-manual-payment" });
  await page.keyboard.press("Escape");

  if (!isMobile(testInfo)) {
    await page.goto("/admin/reports");
    await page.getByText("Metric definitions").click();
    await shot(page, testInfo, "admin-reports-definitions");
  }

  await guest.dispose();
  await staff.dispose();
});
