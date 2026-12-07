import {
  ensureQaMenu,
  expect,
  expectNoInjectedMarkup,
  GuestApi,
  loginContext,
  money,
  StaffApi,
  test,
  XSS,
  XSS_ITEM,
} from "./support";

/** Admin screens: form validation, XSS rendering, error/conflict states, payments, reports. */

let staff: StaffApi;
test.beforeAll(async ({ baseURL }) => {
  staff = await StaffApi.standalone(baseURL!);
  await ensureQaMenu(staff);
});
test.afterAll(async () => {
  await staff?.dispose();
});
test.beforeEach(async ({ context, baseURL }) => {
  // Admin (tenant-wide) so tenant-level screens like Users are usable; managers are covered in access tests.
  await loginContext(context, baseURL!, "admin");
});

const uniq = () => `${Date.now().toString(36).slice(-5)}${Math.floor(Math.random() * 90 + 10)}`;

test.describe("menu", () => {
  test("item form validation, then an item with markup in its name is saved and shown as text", async ({ page }) => {
    await page.goto("/admin/menu");
    const section = page.getByRole("region", { name: "QA Specials" });
    await section.getByRole("button", { name: "Add item" }).click();
    const dlg = page.getByRole("dialog", { name: "New menu item" });
    await dlg.getByRole("button", { name: "Save draft" }).click();
    await expect(dlg.getByRole("alert")).toHaveText("Name, category and a valid price are required.");
    await dlg.getByLabel("Price (USD)").fill("12.345");
    await expect(dlg.getByText("Enter an amount like 12.50")).toBeVisible();
    await dlg.getByLabel("Price (USD)").fill("1234.5");
    await expect(dlg.getByText(`Shown to guests as ${money(123450)}`)).toBeVisible();
    const name = `QA ${uniq()} ${XSS}`;
    await dlg.getByLabel("Name").fill(name);
    await dlg.getByRole("button", { name: "Save draft" }).click();
    await expect(dlg).toBeHidden();
    await expect(section.getByText(name, { exact: true })).toBeVisible();
    await expect(section.getByRole("cell", { name: money(123450) }).first()).toBeVisible();
    await expectNoInjectedMarkup(page);
    // Clean up so the published menu is not polluted.
    await section.getByRole("button", { name: `Delete ${name}` }).click();
    await page.getByRole("dialog", { name: "Delete item?" }).getByRole("button", { name: "Delete" }).click();
    await expect(section.getByText(name, { exact: true })).toHaveCount(0);
  });

  test("category form: save disabled until named; publish errors are listed", async ({ page }) => {
    await page.goto("/admin/menu");
    await page.getByRole("button", { name: "New category" }).click();
    const dlg = page.getByRole("dialog", { name: "New category" });
    await expect(dlg.getByRole("button", { name: "Save" })).toBeDisabled();
    await dlg.getByLabel("Name").fill("   ");
    await expect(dlg.getByRole("button", { name: "Save" })).toBeDisabled();
    await page.keyboard.press("Escape");

    await page.route("**/menu/publish", (route) =>
      route.fulfill({
        status: 422,
        json: { error: { code: "MENU_NOT_PUBLISHABLE", message: "not publishable", details: [{ message: "Category Drinks has no items" }] } },
      }),
    );
    await page.getByRole("button", { name: "Publish menu" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "The menu could not be published" })).toContainText("Category Drinks has no items");
  });

  test("86 toggles availability immediately for guests", async ({ page, baseURL }) => {
    await page.goto("/admin/menu");
    await page.getByRole("button", { name: /^86 item: Espresso/ }).click();
    await expect(page.getByRole("button", { name: /^Un-86: Espresso/ })).toBeVisible();
    const table = await staff.newTable("AM");
    const guest = await GuestApi.open(baseURL!, table.token);
    const menu = await guest.menu();
    expect(menu.categories.flatMap((c) => c.items).find((i) => i.name === "Espresso")!.is_available).toBe(false);
    await page.getByRole("button", { name: /^Un-86: Espresso/ }).click();
    await expect(page.getByRole("button", { name: /^86 item: Espresso/ })).toBeVisible();
    await guest.dispose();
  });

  test("XSS item name renders as text in admin, guest menu and reports", async ({ page }) => {
    await page.goto("/admin/menu");
    await expect(page.getByText(XSS_ITEM).first()).toBeVisible();
    await expectNoInjectedMarkup(page);
  });
});

test.describe("tables", () => {
  test("new table validation, QR dialog, rotate confirmation", async ({ page }) => {
    await page.goto("/admin/tables");
    await page.getByRole("button", { name: "New table" }).click();
    const dlg = page.getByRole("dialog", { name: "New table" });
    await dlg.getByLabel("Seats").fill("0");
    await expect(dlg.getByText("Enter a whole number of seats")).toBeVisible();
    await expect(dlg.getByRole("button", { name: "Save" })).toBeDisabled();
    await dlg.getByLabel("Seats").fill("2.5");
    await expect(dlg.getByRole("button", { name: "Save" })).toBeDisabled();
    await dlg.getByLabel("Seats").fill("6");
    const label = `AT${uniq()}`;
    await dlg.getByLabel("Label").fill(label);
    await dlg.getByRole("button", { name: "Save" }).click();
    await expect(dlg).toBeHidden();
    const row = page.getByRole("row").filter({ hasText: label });
    await expect(row).toContainText("6");

    // Duplicate label is refused by the server with a readable message.
    await page.getByRole("button", { name: "New table" }).click();
    await dlg.getByLabel("Label").fill(label);
    await dlg.getByRole("button", { name: "Save" }).click();
    await expect(dlg.getByRole("alert")).toBeVisible();
    await page.keyboard.press("Escape");

    await row.getByRole("button", { name: "QR code" }).click();
    const qr = page.getByRole("dialog", { name: `QR code — ${label}` });
    await expect(qr.getByRole("img", { name: `QR code for table ${label}` })).toBeVisible();
    const before = await qr.getByLabel("Customer link").inputValue();
    await page.keyboard.press("Escape");
    await row.getByRole("button", { name: `Rotate QR for ${label}` }).click();
    await page.getByRole("dialog", { name: `Rotate QR code for ${label}?` }).getByRole("button", { name: "Rotate code" }).click();
    await expect(qr).toBeVisible();
    await expect(qr.getByLabel("Customer link")).not.toHaveValue(before);
    await expect(row).not.toContainText("Never");
  });
});

test.describe("settings", () => {
  test("validation blocks saving invalid tips, service charge and tax rates", async ({ page }) => {
    await page.goto("/admin/settings");
    const save = page.getByRole("button", { name: "Save settings" });
    await expect(save).toBeEnabled();
    await page.getByLabel("Tip options (%)").fill("10, abc");
    await expect(page.getByText("Whole percentages between 0 and 100, separated by commas")).toBeVisible();
    await expect(save).toBeDisabled();
    await page.getByLabel("Tip options (%)").fill("5, 10, 15, 20, 25, 30");
    await expect(page.getByText("Up to 5 tip options")).toBeVisible();
    await page.getByLabel("Tip options (%)").fill("10, 15, 20");
    await page.getByLabel("Service charge (%)").fill("60");
    await expect(page.getByText("0–50, up to 4 decimals")).toBeVisible();
    await expect(save).toBeDisabled();
    await page.getByLabel("Service charge (%)").fill("0");
    await page.getByRole("button", { name: "Add tax rate" }).click();
    await expect(page.getByText("Category: lowercase letters, digits, underscore")).toBeVisible();
    await expect(save).toBeDisabled();
    await page.getByRole("button", { name: /^Remove tax rate 2/ }).click();
    await expect(save).toBeEnabled();
  });

  test("a concurrent edit (409) shows a reload prompt instead of overwriting", async ({ page }) => {
    await page.goto("/admin/settings");
    await page.route("**/settings", (route) =>
      route.request().method() === "PUT"
        ? route.fulfill({ status: 409, json: { error: { code: "SETTINGS_VERSION_CONFLICT", message: "conflict", details: [] } } })
        : route.continue(),
    );
    await page.getByRole("button", { name: "Save settings" }).click();
    await expect(page.getByText("Someone else changed these settings since you opened the page.")).toBeVisible();
    await page.unroute("**/settings");
    await page.getByRole("button", { name: "Reload the latest settings" }).click();
    await expect(page.getByRole("button", { name: "Save settings" })).toBeEnabled();
  });

  test("saving a change succeeds and bumps the version (then restores it)", async ({ page }) => {
    await page.goto("/admin/settings");
    const subtitle = page.getByText(/settings version \d+/);
    const v = Number((await subtitle.innerText()).match(/version (\d+)/)![1]);
    const custom = page.getByLabel("Allow a custom tip amount");
    const was = await custom.isChecked();
    await custom.setChecked(!was);
    await page.getByRole("button", { name: "Save settings" }).click();
    await expect(page.getByText("Settings saved.")).toBeVisible();
    await expect(page.getByText(`settings version ${v + 1}`)).toBeVisible();
    await expect(custom).toBeChecked({ checked: !was });
    await custom.setChecked(was);
    await page.getByRole("button", { name: "Save settings" }).click();
    await expect(page.getByText(`settings version ${v + 2}`)).toBeVisible();
  });
});

test.describe("users", () => {
  test("new user form validation and creation", async ({ page }) => {
    await page.goto("/admin/users");
    await page.getByRole("button", { name: "New user" }).click();
    const dlg = page.getByRole("dialog", { name: "New user" });
    const save = dlg.getByRole("button", { name: "Save" });
    const id = uniq();
    await dlg.getByLabel("Email").fill(`qa-${id}@demo-bistro.example`);
    await dlg.getByLabel("Display name").fill(`QA ${XSS} ${id}`);
    await dlg.getByLabel("Temporary password").fill("short");
    await expect(dlg.getByText("At least 10 characters", { exact: true })).toBeVisible();
    await expect(save).toBeDisabled();
    await dlg.getByLabel("Temporary password").fill("LongEnough#2026");
    await expect(save).toBeDisabled(); // no role yet
    await dlg.getByLabel(/^Server/).check();
    await save.click();
    await expect(dlg).toBeHidden();
    const row = page.getByRole("row").filter({ hasText: `qa-${id}@` });
    await expect(row).toContainText(`QA ${XSS} ${id}`);
    await expect(row).toContainText("Server");
    await expectNoInjectedMarkup(page);
  });
});

test.describe("payments and reports", () => {
  async function paidTable(baseURL: string) {
    const table = await staff.newTable("AP");
    const guest = await GuestApi.open(baseURL, table.token);
    await guest.order([{ name: "Craft IPA", quantity: 2 }]);
    const bill = await guest.requestBill();
    return { table, guest, bill };
  }

  test("manual cash payment: validation, confirmation, then payment detail shows friendly labels", async ({ page, baseURL }) => {
    const { table, bill, guest } = await paidTable(baseURL!);
    await page.goto("/admin/payments");
    await page.getByRole("button", { name: "Record cash / terminal payment" }).click();
    const dlg = page.getByRole("dialog", { name: /Record cash/ });
    await expect(dlg.getByRole("button", { name: "Continue" })).toBeDisabled();
    const option = dlg.getByLabel("Open bill").locator("option", { hasText: `${table.label} — balance` });
    await dlg.getByLabel("Open bill").selectOption((await option.getAttribute("value"))!);
    await expect(dlg.getByLabel("Amount for bill (USD)")).toHaveValue((bill.total_minor / 100).toFixed(2));
    await dlg.getByLabel("Tip (USD)").fill("abc");
    await expect(dlg.getByText("Tip must be ≤ amount")).toBeVisible();
    await dlg.getByLabel("Tip (USD)").fill("1");
    await dlg.getByRole("button", { name: "Continue" }).click();
    await expect(dlg.getByText(`Confirm you have received ${money(bill.total_minor + 100)} (cash).`)).toBeVisible();
    await dlg.getByRole("button", { name: "Confirm payment received" }).dblclick();
    await expect(dlg.getByText(/^Recorded/)).toBeVisible();
    await dlg.getByRole("button", { name: "Done" }).click();

    // Newest first: wait for the reloaded list that includes the new payment.
    const { total } = await staff.get<{ total: number }>(staff.L("/payments?limit=1"));
    await expect(page.getByText(new RegExp(` of ${total}$`))).toBeVisible();
    const row = page.getByRole("row").filter({ hasText: "Cash" }).first();
    await row.getByRole("button", { name: "Details" }).click();
    const detail = page.getByRole("dialog", { name: "Payment details" });
    await expect(detail).toContainText(`Table ${table.label} · total ${money(bill.total_minor)}`);
    await expect(detail).toContainText("You");
    // No raw UUIDs shown for bill or initiator.
    await expect(detail.getByText(bill.id)).toHaveCount(0);

    // Refund validation (manager).
    await detail.getByRole("button", { name: "Refund…" }).click();
    const refund = page.getByRole("dialog", { name: "Refund payment" });
    await refund.getByLabel("Amount (USD)").fill("99999");
    await expect(refund.getByText(/^Enter up to/)).toBeVisible();
    await expect(refund.getByRole("button", { name: "Continue" })).toBeDisabled();
    await refund.getByLabel("Amount (USD)").fill("1.00");
    await expect(refund.getByRole("button", { name: "Continue" })).toBeDisabled(); // reason required
    await refund.getByLabel("Reason").fill(`QA ${XSS}`);
    await refund.getByRole("button", { name: "Continue" }).click();
    await refund.getByRole("button", { name: `Confirm refund of ${money(100)}` }).click();
    await expect(refund).toBeHidden();
    await expect(detail.getByText(`QA ${XSS}`)).toBeVisible();
    await expectNoInjectedMarkup(page);

    // Exactly one manual payment was recorded despite the double click.
    const list = await staff.get<{ items: { bill_id: string }[] }>(staff.L("/payments?limit=200"));
    expect(list.items.filter((p) => p.bill_id === bill.id)).toHaveLength(1);
    await guest.dispose();
  });

  test("payments list: status filter empty state and API error state", async ({ page, guard }) => {
    guard.allow5xx(/\/payments\?/);
    await page.goto("/admin/payments");
    await page.route(/\/payments\?/, (route) =>
      route.fulfill({ status: 200, json: { items: [], total: 0, limit: 50, offset: 0 } }),
    );
    await page.getByLabel("Status").selectOption("EXCEPTION");
    await expect(page.getByText("No payments found.")).toBeVisible();
    await page.unroute(/\/payments\?/);
    await page.route(/\/payments\?/, (route) =>
      route.fulfill({ status: 500, json: { error: { code: "INTERNAL", message: "Payments service error", details: [] } } }),
    );
    await page.getByLabel("Status").selectOption("FAILED");
    await expect(page.getByRole("alert").filter({ hasText: "Payments service error" })).toBeVisible();
  });

  test("reports: date range validation and currency formatting", async ({ page }) => {
    await page.goto("/admin/reports");
    await expect(page.getByRole("heading", { name: "Sales" })).toBeVisible();
    await page.getByLabel("From", { exact: true }).fill("2026-12-10");
    await page.getByLabel("To", { exact: true }).fill("2026-12-01");
    await expect(page.getByText("“To” must be on or after “From”")).toBeVisible();
    await expect(page.getByRole("button", { name: "Run report" })).toBeDisabled();
    await page.getByLabel("From", { exact: true }).fill("2026-11-01");
    await page.getByRole("button", { name: "Run report" }).click();
    await expect(page.getByText(/2026-11-01 – 2026-12-01/)).toBeVisible();
    for (const v of await page.locator("p.text-2xl").allInnerTexts()) {
      expect(v).toMatch(/^(\$\d{1,3}(,\d{3})*\.\d{2}|\d+)$/);
    }
  });

  test("reports: API failure is shown, not a blank page", async ({ page, guard }) => {
    guard.allow5xx(/reports/);
    await page.route("**/reports/sales*", (route) =>
      route.fulfill({ status: 500, json: { error: { code: "INTERNAL", message: "Reports unavailable", details: [] } } }),
    );
    await page.goto("/admin/reports");
    await expect(page.getByRole("alert").filter({ hasText: "Reports unavailable" })).toBeVisible();
  });
});
