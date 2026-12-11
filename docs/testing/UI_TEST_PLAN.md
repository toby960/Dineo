# SmartServe AI: complete UI test plan

| | |
|---|---|
| Scope | Everything a person can do through the web app: guest table pages, staff service screens (Floor, Orders, Tasks, Kitchen), management screens (Menu, Tables & QR, Payments, Reports, Users, Settings), sign-in and accounts |
| Out of scope | Load and performance (see `LOAD_TEST_REPORT.md`), automated API tests (see `QA_PLAN.md`), Release 2–4 features (AI assistant, inventory, forecasting) |
| Method | Manual, black-box, through the browser, with the seeded demo data below |
| Source of truth | Written from the application code (screens, validation, error messages) as of this commit. Where the code and a sensible expectation disagree, the case is listed in section 14 as a known issue |

How to read the cases:

- **ID** is stable; quote it in bug reports.
- **P** is priority. P1 means money, data safety, security or a broken core journey; it must pass before release. P2 is an important function or edge case. P3 is cosmetic or a rare path.
- **Expected** quotes the exact on-screen text where it matters. If the wording differs, log it as P3.
- Cases marked ♻ change the seeded state. Run them in order within a section, or reset (section 1.4) to repeat them.

---

## 1. Test environment and data

### 1.1 Environment

| Item | Value |
|---|---|
| Web app | http://localhost:3000 |
| API | http://127.0.0.1:8100 in this checkout (8000 by default) |
| Payment provider | Built-in **fake provider** (sandbox page with Approve and Decline); no real money |
| Browsers | Chrome (latest) is the main browser. Safari and Firefox get a smoke pass of sections 3, 4 and 7 |
| Screen sizes | Phone 390×844 (Chrome device toolbar, iPhone 12–15), small phone 320×568, tablet 768×1024, desktop 1440×900, kitchen screen 1920×1080 |
| Tools | Chrome DevTools: device toolbar, Network tab (Offline throttling), Application tab (cookies and localStorage) |

### 1.2 Loading the seed data

Run these on a **fresh** database, in this order. Section 1.4 shows how to get a fresh database.

| Step | Command | What it adds |
|---|---|---|
| 1 | `make seed` | Demo Bistro — Main Street: settings, 5 staff accounts, 3 stations, 13-item menu, tables T1–T8 |
| 2 | `make seed-live` | Five finished parties earlier today, plus every table in a different stage of service (refuses to run twice) |
| 3 | `make seed-edge` | Second location, second restaurant, awkward menu items, special users and tables (safe to re-run) |

Each script prints the table links at the end. Keep that output: the links change on every reset. Staff can also copy any table link from **Tables & QR → QR code → Copy link**.

### 1.3 What the seed data contains

**Staff accounts** (all synthetic):

| Account | Password | Role and scope | Use it for |
|---|---|---|---|
| admin@demo-bistro.example | DemoAdmin#2026 | Admin, all locations | Users, restaurant profile, everything |
| manager@demo-bistro.example | DemoManager#2026 | Manager, Main Street only | Day-to-day management; has **no** Users page |
| kitchen@demo-bistro.example | DemoKitchen#2026 | Kitchen, Main Street | Kitchen display, sold-out switch |
| server@demo-bistro.example | DemoServer#2026 | Server, Main Street | Floor, Orders, Tasks |
| cashier@demo-bistro.example | DemoCashier#2026 | Cashier, Main Street | Payments (cash and terminal) |
| multi@demo-bistro.example | DemoMulti#2026 | Manager at Main Street **and** Riverside | Location switcher |
| riverside@demo-bistro.example | DemoRiver#2026 | Server, Riverside only | Location isolation |
| newhire@demo-bistro.example | Welcome#2026-temp | Server, temporary password | Forced password change |
| former@demo-bistro.example | DemoFormer#2026 | Deactivated server | Blocked sign-in |
| admin@harbor-cafe.example | HarborAdmin#2026 | Admin of a **different restaurant** | Restaurant-to-restaurant isolation |

**Main Street settings:**

| Setting | Value |
|---|---|
| Currency and timezone | USD, America/New_York |
| Tax | 8.875%, added on top of prices |
| Tip choices | 10, 15 and 20%, plus a custom tip |
| Bill splitting | Allowed |
| Order acceptance | Automatic |
| Several phones per table | Shared session |
| Guest cancel window | 60 seconds |

**Riverside settings** (the opposite configuration):

| Setting | Value |
|---|---|
| Timezone | America/Los_Angeles |
| Prices | Include 9.5% tax |
| Service charge | 12.5% |
| Tips | **None** |
| Bill splitting | **Disabled** |
| Order acceptance | **Manual**: staff accept each order |
| Several phones per table | **One phone per table** |
| Guest cancel window | **0 seconds**: guests can't cancel |

**Main Street tables after `make seed-live` and `make seed-edge`:**

| Table | State | Detail |
|---|---|---|
| T1 | Available | Free for full journeys |
| T2 | Seated | Session open, nothing ordered |
| T3 | Ordering | Order waiting in the kitchen (burgers "No pickles on one burger please", fries, lemonades) |
| T4 | Ordering | Cooking on Grill and Bar (steak "Rare", salmon "Sauce on the side", 2 IPAs) |
| T5 | Ordering | Food ready, serve task open |
| T6 | Dining + **Assistance: Allergy question** | Mains served; desserts cooking ("One with a birthday candle") |
| T7 | Paying | Bill $37.02 requested, unpaid |
| T8 | Paid – clear table | Paid online |
| T9 | Out of service | Reason "Wobbly leg, waiting for repair" |
| T10 | Available | QR rotated; the seed prints the **old** link, which must fail |
| Patio 12 - window seat by the fountain | Available | Longest table label (38 of 40 characters) |

**Other locations and restaurants:** Riverside tables R1 and R2 (Available). Harbor Cafe table H1.

**Menu at Main Street:**

| Category | Items | Notes |
|---|---|---|
| Starters | Crispy Calamari, Burrata & Heirloom Tomato, Truffle Fries, Soup of the Day | Soup is **86'd** (sold out). Fries and Soup have **unverified** allergens |
| Mains | Bistro Burger, Steak Frites, Grilled Salmon, Wild Mushroom Risotto | Burger: Doneness required (pick 1) and Add-ons optional (up to 3, priced). Steak: Doneness |
| Desserts | Chocolate Fondant, Lemon Tart | |
| Drinks | House Lemonade, Craft IPA, Espresso | Bar station |
| QA Test Items | Tap Water $0.00; Wagyu Tasting Menu for Two $350.00; a 120-character pork name with a very long description; `<b>Bold</b> <img src=x onerror=alert(1)> Special`; Mystery Bread (no description, unverified); Market Fish Plate (**pick exactly 2 sides**) | Edge cases |
| Brunch (hidden) | Eggs Benedict | Category **inactive**: guests must never see it |

**Report figures for the seed day** (Main Street, today, before any testing):

| Figure | Value |
|---|---|
| Payments | 5 |
| Collected | $798.84 |
| Tips | $100.47 |
| Refunds | 1, $18.95 |
| Net collected | $779.89 |
| Bills settled | 5 |
| Cancelled orders | 1 |

**Worked bill examples** (from the real calculator):

| Case | Result |
|---|---|
| Main Street: Bistro Burger (Medium + Smoked bacon) $21.45 + Craft IPA $8.00 | Subtotal $29.45, Tax $2.61, Total **$32.06** |
| Same, split 3 ways | $10.69 / $10.69 / $10.68 (the extra cents go to the first shares) |
| Same, 15% tip on the full balance | Tip $4.81, Pay **$36.87** |
| Same, with a 10% discount | Discount $2.95, Tax $2.35, Total $28.85 |
| Riverside: Fish Tacos $16.00 + Iced Tea $4.50 | Subtotal $20.50, Service charge $2.56, "Tax (included)" $1.78, Total **$23.06** |

### 1.4 Reset to the seeded state

This deletes all local SmartServe data, in the `smartserve-pg` container only.

1. Stop the API.
2. Recreate the database:

   ```bash
   docker exec smartserve-pg psql -U smartserve -d postgres \
     -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='smartserve' AND pid<>pg_backend_pid();" \
     -c "DROP DATABASE smartserve;" -c "CREATE DATABASE smartserve OWNER smartserve;"
   ```

3. Load the configuration and create the tables:

   ```bash
   set -a; . ./.env; set +a
   make migrate
   ```

4. Start the API.
5. Load the seed data. Use port 8100 in this checkout:

   ```bash
   export SMARTSERVE_API_URL=http://127.0.0.1:8100
   make seed && make seed-live && make seed-edge
   ```

Restarting the API also clears rate-limit counters. They are held in memory.

### 1.5 Ways to play several people at once

- **Separate cookies per person.** Each person needs their own cookie jar: a normal window, an incognito window, or a separate Chrome profile.
- **One browser can be one staff member and one guest at the same time.** Staff and table cookies don't clash. It can't be two staff members.
- **"Another phone" at the same table:** an incognito window or a second browser.
- **Watching live updates:** keep Kitchen, Floor and a guest table open side by side. Changes must appear within a few seconds without refreshing. The fallback refresh is every 8–20 seconds when live updates drop.

---

## 2. Sign-in, accounts and sessions

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| AUTH-01 | Valid sign-in, each role | Sign in as admin, manager, kitchen, server and cashier in turn | Lands on the role's home. Admin and manager land on Menu (`/admin` redirects to `/admin/menu`). Server and cashier land on Floor. Kitchen lands on Kitchen display. The sidebar shows the name and role | P1 |
| AUTH-02 | Wrong password | Enter the manager email with a wrong password | "Invalid email or password". No hint whether the email exists | P1 |
| AUTH-03 | Unknown email | Enter nobody@demo-bistro.example | Same message as AUTH-02 | P1 |
| AUTH-04 | Deactivated user | Sign in as former@ with the correct password | "Invalid email or password" | P1 |
| AUTH-05 | Empty fields | Leave email and/or password empty | **Sign in** stays disabled | P3 |
| AUTH-06 | Email format and length | Enter `ab`, or a 400-character email | Error "Request validation failed …" (server rule: email 3–320 characters); no crash | P3 |
| AUTH-07 | Sign-in rate limit | Make 11 wrong attempts within 1 minute for the same email | From the 11th: "Too many requests, slow down". A restart or 1 minute clears it. After 20 failures within 15 minutes the email is blocked from any device for the window | P2 |
| AUTH-08 | Temporary password forces a change | Sign in as newhire@ with `Welcome#2026-temp` | Redirected to **Set your password** ("You signed in with a temporary password …"). Any other staff URL typed directly also returns here | P1 |
| AUTH-09 | Password rules on change | On Set/Change password, try: 9 characters; `aaaaaaaaaa`; `password123`; the email itself; same as current; mismatched confirmation; wrong current password | Messages: "Use at least 10 characters." / "Password is too common or easy to guess" / "Password must not be your email address" / "Choose a password different from the current one." / "The new passwords do not match." / "Current password is incorrect" | P2 |
| AUTH-10 | Successful change ♻ | newhire@ sets `NewhirePass#2026` | Lands on Floor. Signing out and back in works with the new password; the old one fails | P1 |
| AUTH-11 | Current-password attempts limit | Enter a wrong current password 6 times within 15 minutes | 6th attempt: "Too many requests, slow down" | P3 |
| AUTH-12 | Sign out | Click **Sign out** | Returns to the sign-in page. The Back button doesn't show staff data, and a staff URL redirects to sign-in | P1 |
| AUTH-13 | Deep link after sign-in | Signed out, open `/admin/reports` | Redirects to `/login?next=/admin/reports`; after sign-in, lands on Reports | P2 |
| AUTH-14 | Unsafe `next` ignored | Open `/login?next=//evil.example` and `/login?next=https://evil.example`, then sign in | Lands on the role home and never leaves the site | P1 |
| AUTH-15 | Session revoked by admin ♻ | Window A: server@ signed in. Window B: admin resets server@'s password (Users) | On its next action or refresh, window A goes to sign-in with "Your session has ended. Please sign in again." | P1 |
| AUTH-16 | Session revoked by deactivation ♻ | As AUTH-15, but admin **Deactivate**s server@, then **Reactivate**s | Window A is signed out. After reactivation the old password works | P1 |
| AUTH-17 | Roles changed while signed in ♻ | Admin edits cashier@ and adds the server role | The cashier is signed out ("Changing roles signs the user out …"). After signing in again, the new nav items appear | P2 |
| AUTH-18 | Staff session expiry | Change the API staff token TTL to a short value in `.env` (`SMARTSERVE_STAFF_TOKEN_TTL_SECONDS=120`), restart, wait | After expiry, the next action shows the sign-in page with "Your session has ended …" (default TTL is 12 hours) | P3 |
| AUTH-19 | Home page | Open `/` | Dark hero "SmartServe", guest hint, **Staff sign in** link opens `/login` | P3 |

---

## 3. Roles, navigation, locations and restaurants

### 3.1 What each role sees

Sign in as each account and compare with the table. ✓ means the item is in the sidebar and the page works. "—" means the item is hidden. Then type each hidden URL directly; the page must refuse it.

| Page | admin | manager | kitchen | server | cashier | multi | riverside |
|---|---|---|---|---|---|---|---|
| Floor `/staff` | ✓ | ✓ | — | ✓ | ✓ | ✓ | ✓ |
| Orders `/staff/orders` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Tasks `/staff/tasks` | ✓ | ✓ | — | ✓ | ✓ | ✓ | ✓ |
| Kitchen `/kitchen` | ✓ | ✓ | ✓ | — | — | ✓ | — |
| Menu `/admin/menu` | ✓ | ✓ | ✓ (86 only) | — | — | ✓ | — |
| Tables & QR | ✓ | ✓ | — | — | — | ✓ | — |
| Payments | ✓ | ✓ | — | ✓ (view) | ✓ (+ record cash) | ✓ | ✓ (view) |
| Reports | ✓ | ✓ | — | — | — | ✓ | — |
| Users | ✓ | — | — | — | — | — | — |
| Settings | ✓ | ✓ | — | — | — | ✓ | — |

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| ROLE-01 | Sidebar per role | Check the matrix above for every account | Matches exactly | P1 |
| ROLE-02 | Direct URL to a forbidden page | As kitchen@, open `/admin/reports`, `/admin/settings`, `/staff`. As server@, open `/kitchen` and `/admin/users` | A "permission" screen: lock icon, "You don't have permission to view this page." (admin) or "You don't have permission to …" (service pages). No data appears | P1 |
| ROLE-03 | Kitchen on Menu | kitchen@ opens Menu | Only **86 item** / **Un-86** buttons; no Edit, Delete, New category, Publish | P1 |
| ROLE-04 | Server on Payments | server@ opens Payments → Details on a payment | No **Refund…**, no **Record cash / terminal payment** | P1 |
| ROLE-05 | Cashier refunds | cashier@ → Payments → Details | **Record cash / terminal payment** is present; **Refund…** is absent | P1 |
| ROLE-06 | Manager and restaurant profile | manager@ → Settings → Restaurant profile → change phone → **Save profile** | "You don't have permission to do that." (only an all-locations admin can save the profile). Location settings save normally | P2 |
| ROLE-07 | Manager on Users | manager@ types `/admin/users` | Permission screen | P1 |

### 3.2 Locations

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| LOC-01 | Location switcher shown | Sign in as multi@ | A **Location** dropdown in the sidebar with both locations. It is not shown for single-location accounts | P1 |
| LOC-02 | Switching reloads everything | multi@: on Floor, switch to Riverside, then visit Orders, Kitchen, Menu, Tables, Payments, Reports and Settings | Every page shows only Riverside data (R1/R2 tables, Riverside Plates menu, Los Angeles time, Riverside settings). Switching back shows Main Street | P1 |
| LOC-03 | Choice remembered | multi@ picks Riverside, reloads the page, signs out and in | Riverside stays selected in that browser | P3 |
| LOC-04 | Single-location staff stay in their location | Sign in as riverside@ | Only Riverside tables and orders. No dropdown | P1 |
| LOC-05 | Location ID tampering | As riverside@, copy a Main Street location ID from multi@'s network tab and call a page with it, e.g. edit localStorage `ss.location` to the Main Street ID and reload | No Main Street data; it falls back to Riverside, or shows "Location not found" | P1 |
| LOC-06 | Admin sees all locations | admin@ | Dropdown lists Main Street and Riverside | P2 |

### 3.3 Separate restaurants

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| TEN-01 | Harbor admin sees only Harbor | Sign in as admin@harbor-cafe.example; browse every page | Only Harbor Cafe data: H1, Clam Chowder, its own users. No Demo Bistro names, orders, payments, users or reports anywhere | P1 |
| TEN-02 | Demo Bistro can't see Harbor | admin@demo-bistro: Users, Tables, Payments | No Harbor records | P1 |
| TEN-03 | Guest link from another restaurant | With a Demo Bistro guest session open in the same browser, open the Harbor H1 link | You're seated at H1 (Harbor). Demo Bistro's menu, cart and orders aren't shown at H1, and vice versa | P1 |
| TEN-04 | Same email in two restaurants | As Harbor admin, create a user with email server@demo-bistro.example | Refused: "A user with this email already exists" (emails are unique across the whole system) | P2 |

---

## 4. Guest: arriving at the table

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| QR-01 | Open a free table | Open the T1 link at phone size | "Finding your table…", then the menu. Header: "Demo Bistro — Main Street", "Table T1", **Call staff**. Floor shows T1 as **Seated** within seconds | P1 |
| QR-02 | Second phone joins (shared) | Open the T2 link in incognito | Joins the same session; Floor's T2 card shows "Session open · 2 devices" | P1 |
| QR-03 | Same phone rescans | Reload the T1 link in the same window | Same session, same cart; not a new session | P2 |
| QR-04 | One phone per table (Riverside) | Open R1 in window A, then in incognito window B | B: "This table is already in use" / "Another party has an open session at this table …" | P1 |
| QR-05 | Rotated QR | Open the **old T10 link** from the `seed-edge` output | "We don't recognise this table code" / "The QR code may be old or damaged …". The **current** T10 link works | P1 |
| QR-06 | Out-of-service table | Open the T9 link | "This table isn't ready yet" / "It's being cleared or is out of service …" | P1 |
| QR-07 | Table being cleared | Open the T8 link (Paid – clear table) | Same message as QR-06 | P1 |
| QR-08 | Made-up or edited link | Change one character of a link; use a 5-character token; use `/t/../../admin` | "We don't recognise this table code"; never another table's data or an error page | P1 |
| QR-09 | Scan rate limit | Reload a QR link 31 times within a minute (or 21 times on one link) | "Please wait a moment" / "Too many attempts — try again in a minute." with **Try again**, which works after a minute | P2 |
| QR-10 | Session ended by staff while seated ♻ | Guest on T2; staff **Close session** on T2 with a reason | Within about 15 seconds the guest sees "Your table session has ended" / "Scan the QR code on your table to start again …" | P1 |
| QR-11 | Session ends after paying | After a paid visit (GJ-01), staff vacates the table; the guest reloads | "Thank you for dining with us!" / "Your bill is paid and your visit is complete …" | P2 |
| QR-12 | Guest token expiry | Shorten `SMARTSERVE_TABLE_TOKEN_TTL_SECONDS` (default 6 hours), restart, wait | The guest gets "Your table session has ended" and can rescan | P3 |
| QR-13 | Long table label | Open the "Patio 12 - window seat by the fountain" link at 320 px wide | The header label wraps or truncates neatly; no horizontal scrolling; **Call staff** stays usable | P3 |
| QR-14 | Two restaurants, one phone | See TEN-03 | — | P1 |

---

## 5. Guest: menu and dish details

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| MENU-01 | Categories and sticky bar | Scroll the T1 menu | The category chip bar stays visible; the active chip follows the scroll; tapping a chip jumps to it | P2 |
| MENU-02 | Search | Search "salmon", "LEMON", "aioli" (description), "zzz" | Matching dishes, case-insensitive, name and description. "zzz": "No dishes match your search" / "Try another word." The chip bar is hidden while searching | P2 |
| MENU-03 | Sold-out item | Look at Soup of the Day | Card dimmed and dashed, price struck through, "Unavailable right now"; tapping doesn't open it | P1 |
| MENU-04 | Hidden category | Look for "Brunch (hidden)" or Eggs Benedict | Not visible anywhere, including search | P1 |
| MENU-05 | Allergen display | Open Truffle Fries, Crispy Calamari, Tap Water | Fries: "Allergen information has not been verified. Please ask staff before ordering." Calamari: "Contains: molluscs, gluten, eggs …". Tap Water: "No major allergens are listed …" | P1 |
| MENU-06 | Dietary labels | Check Wild Mushroom Risotto and House Lemonade | Badges (vegetarian, gluten-free / vegan, gluten-free) | P3 |
| MENU-07 | HTML in a name is shown as text | Find the `<b>Bold</b> <img …> Special` item and open it | Exact characters shown; nothing bold, no broken image, **no pop-up** on any screen it appears on (menu, cart, orders, bill, kitchen, staff orders, reports) | P1 |
| MENU-08 | Long name and description | Open the pork shoulder item at 320 px | Wraps; no overflow off-screen; the sheet scrolls; the Add button stays reachable | P2 |
| MENU-09 | Zero price | Open Tap Water | "$0.00"; can be added | P2 |
| MENU-10 | High price | Open Wagyu Tasting Menu | "$350.00", formatted with separators where applicable | P3 |
| MENU-11 | Item sold out while the guest is looking ♻ | Guest has the menu open; kitchen 86's Grilled Salmon | Within about 60 seconds (menu refresh) the card shows unavailable without a reload | P2 |
| MENU-12 | Menu never published | Open a table link at a location that has never published a menu (needs a location created through the API) | "Menu not available" with **Try again** | P3 |
| MENU-13 | Ordering closed notice | Open the T7 link (bill already requested) | Info "Ordering is closed for this table (the bill has been requested). You can still view the menu." Dish sheets show the button "Ordering closed" | P1 |

### 5.1 Dish sheet, options and quantities

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| ITEM-01 | Required single choice | Open Bistro Burger; press Add without a doneness | "Please choose an option for Doneness." Doneness uses radio buttons; once chosen it can't be cleared | P1 |
| ITEM-02 | Optional multi-choice limit | Burger: select 3 add-ons | The 4th add-on is disabled; the chip reads "Optional · choose up to 3" | P1 |
| ITEM-03 | Price updates with options | Burger: Medium + Smoked bacon + Avocado, quantity 2 | Button "Add · $46.90" ((18.95 + 2.50 + 2.00) × 2) | P1 |
| ITEM-04 | Exactly-two group | Market Fish Plate: choose 1 side → Add; choose 2; try a 3rd | "Please choose at least 2 for Choose two sides."; with 2 the 3rd is disabled; chip "Required · choose 2"; Grilled veg adds $1.50 | P1 |
| ITEM-05 | Quantity limits | Use − at 1 and + up to 50 | Doesn't go below 1 or above 50 | P2 |
| ITEM-06 | Note length | Paste 250 characters into special instructions | Stops at 200; counter "200/200"; hint "For allergies, please also tell a member of staff." | P2 |
| ITEM-07 | Note with odd characters | Note: `<script>alert(1)</script>`, emoji 🍔, line breaks, leading spaces | Saved as plain text (line breaks become spaces, trimmed); shown safely on cart, kitchen and staff orders; no pop-up | P1 |
| ITEM-08 | Same dish twice merges | Add Craft IPA ×1, then again ×2 with the same options and note | One cart line, quantity 3. A different note or options gives a separate line | P2 |
| ITEM-09 | Option sold out ♻ | Manager 86's the Medium option (Menu → Modifier groups → Doneness → 86) | On the guest sheet "Medium (unavailable)" is disabled. If **all** doneness options are 86'd, the burger shows as unavailable | P2 |
| ITEM-10 | Close without adding | Open a dish, choose options, close the sheet | Nothing added; the cart count is unchanged | P3 |

---

## 6. Guest: cart and placing orders

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| CART-01 | Empty cart | Open Cart on a fresh table | "Your cart is empty" / "Pick something delicious …" + **Browse the menu** | P3 |
| CART-02 | Cart badge and floating bar | Add 3 items | Bottom tab "Cart" shows 3; the menu shows "View order (3) · $…" | P2 |
| CART-03 | Change and remove | Use +/− and **Remove** | Totals update; − at 1 removes the line; + stops at 50 silently | P2 |
| CART-04 | Cart survives reload | Add items, reload, close the tab and reopen the link | Cart is still there (same browser) | P2 |
| CART-05 | Each phone has its own cart | Shared table: phone A adds items; phone B opens Cart | B's cart is empty (carts are per phone; orders and bill are shared) | P2 |
| CART-06 | Estimate wording | View the summary | "Estimated subtotal (n items)" and "Taxes and the final total are calculated by the restaurant and shown on your bill." | P3 |
| CART-07 | Place order ♻ | **Send order to kitchen** | Goes to My orders with "Thanks! Your order #NNNN has been sent to the kitchen." Kitchen tickets appear on the right stations within seconds; the table becomes **Ordering** | P1 |
| CART-08 | Double tap | Double-click **Send order to kitchen** quickly | Exactly **one** order (check staff Orders) | P1 |
| CART-09 | Lost connection while sending | DevTools → Network → Offline; Send; then back Online; press **Retry sending order** | Offline: "Connection problem … retrying won't place a duplicate order." After retry: exactly one order | P1 |
| CART-10 | Item sells out before sending ♻ | Put Grilled Salmon in the cart; manager 86's it; Send | "Some items just sold out"; the line is outlined in red ("No longer available"); **Remove unavailable items** removes it; sending again succeeds | P1 |
| CART-11 | Option sells out before sending ♻ | As CART-10 with the Medium doneness option | "Some choices need updating"; nothing is ordered | P2 |
| CART-12 | Bill requested by another phone | Phone A has items in the cart; phone B requests the bill; A presses Send | "Ordering is closed for this table"; the button is replaced by "This table isn't taking new orders right now …" | P1 |
| CART-13 | 50-line limit | Add 51 different lines (vary notes), then Send | Refused with a clear message; no partial order | P3 |
| CART-14 | Prices come from the restaurant | In DevTools, edit `ss.cart.*` in localStorage to change a price, reload, Send | The order and bill use the menu price, not the edited one | P1 |
| CART-15 | Menu changed between adding and sending ♻ | Manager changes the burger price and publishes; guest sends a burger added earlier | The order is charged the **new published** price (the cart showed an estimate) | P2 |
| CART-16 | $0 order | Order only Tap Water | Order accepted; it appears in the kitchen | P3 |

---

## 7. Guest: tracking orders, cancelling and calling staff

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| ORD-01 | Live progress | After CART-07, keep My orders open; kitchen starts, readies and the server serves | Steps move Received → Preparing → Ready → Served without reloading; "Live" dot is green | P1 |
| ORD-02 | Updates list | Same as ORD-01 | "Updates" shows "Order #N received", "… is ready", etc., newest first (max 5) | P3 |
| ORD-03 | Cancel within window ♻ | Place an order and press **Cancel order** within 60 seconds, before the kitchen starts | Dialog "Cancel order #N?"; afterwards the order shows **Cancelled** with no progress bar; the kitchen ticket disappears; the bill excludes it | P1 |
| ORD-04 | Cancel after the window | Place an order, wait 70 seconds, press **Cancel order** | "Too late to cancel …"; order unchanged | P2 |
| ORD-05 | Cancel after the kitchen started | Kitchen presses Start, then the guest cancels | **Cancel order** disappears once the order is Preparing | P2 |
| ORD-06 | No guest cancel at Riverside | Order at R1, press Cancel immediately | "Too late to cancel …" (window is 0 seconds) | P2 |
| ORD-07 | Rejected order (Riverside) ♻ | Order at R1; multi@ (Riverside) → Orders → **Reject** with a reason | Guest sees **Rejected** and "The restaurant couldn't accept this order. A member of staff can help." | P1 |
| ORD-08 | Several orders | Order twice at the same table | Both listed newest first, each with its own status | P2 |
| ORD-09 | Shared table sees all orders | Phone A orders; phone B opens My orders | B sees A's order | P2 |
| ORD-10 | Call staff | **Call staff** → choose "Allergy question" → **Call staff** | "A member of staff is on the way."; Floor card turns red with "Assistance: Allergy question"; a task "Assist table …" appears; the bell shows "Table … needs assistance" | P1 |
| ORD-11 | Call twice | Call staff again before staff respond | "We've already let the team know — someone will be with you shortly." Only one task | P2 |
| ORD-12 | Call-staff limit | Call 6 times within a minute | "Please wait a moment …" | P3 |
| ORD-13 | All five reasons | Repeat with each reason | Floor and Tasks show General help / Allergy question / Problem with order / Help with payment / Something else | P3 |

---

## 8. Guest: bill, tips, splitting and paying

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| BILL-01 | Running total before requesting | T1 after ordering → **Bill** | "Running total" / "Bill preview" with lines and **Request bill** | P2 |
| BILL-02 | Nothing ordered | T2 → **Bill** | "Nothing to pay yet — your bill will appear here once you've ordered." | P2 |
| BILL-03 | Request bill ♻ | **Request bill** → confirm | Dialog warns "no more orders can be placed". Then "Ready to settle" / "Your bill"; Floor shows **Paying**; the menu shows ordering closed | P1 |
| BILL-04 | Bill maths, Main Street | Order the burger (Medium + bacon) and a Craft IPA; request the bill | Subtotal $29.45, Tax $2.61, Total $32.06 (section 1.3) | P1 |
| BILL-05 | Bill maths, Riverside | Order Fish Tacos + Iced Tea at R1 (accept the order as multi@ first) | Subtotal $20.50, Service charge $2.56, "Tax (included)" $1.78, Total $23.06 | P1 |
| BILL-06 | Tip choices | On a Main Street bill | "No tip", 10%, 15%, 20% (each with the amount) and **Custom**. 15% on $32.06 = $4.81; button "Pay $36.87" | P1 |
| BILL-07 | Custom tip validation | Custom: `abc`, `-1`, `1.234`, more than the bill, `0`, `5` | Invalid values: "Enter an amount up to $…" and **Pay** disabled. `0` and `5` accepted | P2 |
| BILL-08 | No tips at Riverside | Riverside bill | No tip section | P1 |
| BILL-09 | Split equally | Main Street $32.06 bill → **Split equally** → 3 → **Split bill** | Shares $10.69 / $10.69 / $10.68; choose one; Pay shows that share (+ tip) | P1 |
| BILL-10 | Split limits | People = 1, 21, blank, 2.5 | Clamped to 2–20 | P2 |
| BILL-11 | Split disabled at Riverside | Riverside bill | No split option; only full balance | P1 |
| BILL-12 | Pay in shares ♻ | Pay share 1 (Approve); then **Pay another share** for the rest | After share 1: "Payment confirmed", "$… is still due on this table's bill." Bill shows "Paid so far" and "Balance due". After the last share: Paid; table **Paid – clear table** | P1 |
| BILL-13 | Two phones pay at once | Phones A and B both press Pay for the **full** balance | The second gets "Amount changed" (the balance is reserved by the first). No double charge | P1 |
| BILL-14 | Zero-total bill ♻ | New table: order only Tap Water; request the bill | Bill shows Paid immediately; the table goes to **Paid – clear table** | P2 |
| BILL-15 | Bill updates live | Shared table: A requests the bill, B has the Bill tab open | B switches to "Your bill" within about 10 seconds | P2 |
| BILL-16 | Tip settings changed after the bill exists ♻ | Bill open on T1; manager changes tips to 12/18/25 | The existing bill keeps 10/15/20; the **next** new bill shows 12/18/25 | P2 |

### 8.1 Payment outcomes

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| PAY-01 | Approve ♻ | Pay → sandbox page → **Approve** | Sandbox: "TEST PAYMENT PROVIDER" banner, amount, Approve/Decline. Returns to "Confirming payment…" then "Payment confirmed" with the amount and tip. Floor: **Paid – clear table**; the bell shows "Table paid, awaiting clearance"; a **Clear table** task appears | P1 |
| PAY-02 | Decline ♻ | Pay → **Decline** | "Payment not completed" / "You have not been charged …" + **Back to bill**; the bill is still unpaid; paying again works | P1 |
| PAY-03 | Abandon checkout (Back button) | Pay → on the sandbox page press the browser Back button | The bill is **not** marked paid. See known issue KI-11 for retrying straight away | P1 |
| PAY-04 | Sandbox page reopened | Approve, then reopen the same sandbox URL | "This checkout is approved; it can no longer be completed." | P2 |
| PAY-05 | Success page is not proof | Copy the payment status URL from an abandoned checkout and open it | Stays on "Confirming payment…" and later shows "This is taking longer than usual …"; never "Payment confirmed" | P1 |
| PAY-06 | Already paid | After a full payment, open the bill again | "Paid — thank you! A member of staff will clear your table shortly."; no Pay button | P1 |
| PAY-07 | Expired checkout | Start a payment, wait more than 30 minutes, press Approve | Refused ("expired"); bill unpaid | P3 |
| PAY-08 | Payment needing staff | (Developer only) approve with a mismatching amount via the API test hook | Guest: "We need to check this payment" / "Please don't pay again."; staff Payments shows **Exception** | P3 |

---

## 9. Staff: Floor

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| FLOOR-01 | Seeded overview | server@ → Floor | Every table with the right status label: Available, Seated, Ordering, Dining, Paying, Paid – clear table, Out of service (+ reason). Occupancy "7 / 11 tables" (T2–T8) with a coloured bar and one chip per status; "Needs assistance: 1" pulsing | P1 |
| FLOOR-02 | Live update | Keep Floor open while a guest opens T1 | T1 changes to Seated without a reload; "Live" dot green | P1 |
| FLOOR-03 | Clear assistance ♻ | T6 → **Clear assistance** | Red banner disappears; the "Assist table T6" task is completed automatically | P1 |
| FLOOR-04 | Clear a paid table ♻ | T8 → **Vacate** → **Vacate table** → **Start cleaning** → **Cleaning done** | Statuses: Vacated – needs cleaning → Cleaning → Available. The Clear table task is completed at Vacate; a Clean table task appears and completes at the end | P1 |
| FLOOR-05 | Vacate an unpaid table | T7 → **Vacate** | Dialog warns "This table has not finished paying. Only vacate if the guests have left or settled another way." Cancel leaves it unchanged | P1 |
| FLOOR-06 | Close an abandoned session ♻ | T2 → **Close session** without a reason, then with "Guests left" | Without a reason: "A reason is required." With a reason: the table becomes Vacated; the guest is shown "session has ended" | P1 |
| FLOOR-07 | Out of service and back ♻ | manager@: T1 (Available) → **Out of service** with a reason → later **Return to service** | Shows "Out of service" + reason; guests can't open it (QR-06); returns to Available | P2 |
| FLOOR-08 | Out of service blocked with guests | T2 (session open) | No **Out of service** button while a session is open | P2 |
| FLOOR-09 | Waiting too long | Leave T7 (Paying) more than 15 minutes | "… min in status" turns amber | P3 |
| FLOOR-10 | Server can't manage tables | server@ on T9 | No **Return to service** button | P2 |
| FLOOR-11 | Two staff act at once | Two windows on T8; both press Vacate | One succeeds, the other shows a clear error (or nothing changes); state stays correct | P2 |
| FLOOR-12 | Auto-available switched off ♻ | Settings → untick "Table becomes available after cleaning"; clear a table, completing the **Clean table** task in Tasks instead of pressing Cleaning done | The table does **not** become Available; it waits until someone presses **Cleaning done** on the Floor. Tick the setting again afterwards | P3 |

---

## 10. Staff: Orders, Tasks, Kitchen and notifications

### 10.1 Orders

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| SORD-01 | Tabs and counts | server@ → Orders | Tabs Active / Served / Rejected / cancelled / All with counts; Active lists T3–T6 orders oldest first; READY orders have a green border | P2 |
| SORD-02 | Mark served ♻ | T5's READY order → **Mark served** | Moves to Served; T5 becomes Dining; the serve task closes; kitchen tickets for it are bumped | P1 |
| SORD-03 | Staff cancel ♻ | New guest order → staff **Cancel order** with a reason | Guest sees Cancelled; kitchen ticket removed; Reports' cancelled count +1 | P1 |
| SORD-04 | Reason required | Cancel or Reject with an empty reason | "A reason is required." | P3 |
| SORD-05 | Manual acceptance (Riverside) ♻ | Order at R1; multi@ on Riverside opens Kitchen and Orders | Kitchen shows nothing until **Accept** is pressed in Orders; the bell says "New order #N awaiting acceptance"; after Accept the ticket appears | P1 |
| SORD-06 | Accept twice | Two windows press Accept on the same order | No error or duplicate; one ticket | P2 |
| SORD-07 | Long waits | An Active order older than 15 minutes | Its time turns red | P3 |
| SORD-08 | Notes and source | T3's order | "Note: No pickles on one burger please"; source "Guest QR" | P3 |
| SORD-09 | Kitchen and cashier are read-only | kitchen@ or cashier@ on Orders | No Accept/Reject/Serve/Cancel buttons | P2 |

### 10.2 Tasks

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| TASK-01 | Seeded tasks | server@ → Tasks → Open | "Serve order … for table T5" and "Assist table T6 (allergy_question)" | P2 |
| TASK-02 | Claim, start, complete ♻ | Claim → Start → Complete on the assist task | Status Claimed → In progress → Done; "Assigned to you"; disappears from Open; appears in All | P1 |
| TASK-03 | Someone else's task | Server claims a task; cashier opens Tasks | Cashier sees "Assigned to a colleague" and no Start/Complete; acting anyway shows "Someone else has already claimed this task. The list has been refreshed." | P2 |
| TASK-04 | Release | Claim, then **Release** | Back to Unassigned/Open | P3 |
| TASK-05 | Mine filter | Claim one task → **Mine** | Only your tasks; empty: "You have no tasks" | P3 |
| TASK-06 | Old tasks | Leave a task open more than 10 minutes | Age shown in red | P3 |
| TASK-07 | Completing a serve task | Complete "Serve order … T5" | **See KI-01**: today the order stays READY; record what happens | P1 |
| TASK-08 | Automatic tasks | Run GJ-01 and watch Tasks | Serve order (food ready) → auto-done when served; Assist table → done when assistance is cleared; Clear table (paid) → done at Vacate; Clean table (vacated) → done when available | P1 |

### 10.3 Kitchen display

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| KDS-01 | Seeded tickets | kitchen@ → Kitchen, at 1920×1080 | T3 tickets "New"; T4 "In progress"; T5 "Ready · n min" (green); T6 desserts in progress; notes clearly visible | P1 |
| KDS-02 | Station filter | Select Grill, Fryer, Bar, Kitchen | Only that station's tickets; an item on two stations (Steak Frites: Grill + Fryer) appears on both | P1 |
| KDS-03 | Start one item ♻ | On T3 press **Start** on one line | Only that line changes to Preparing; the ticket becomes In progress; the guest sees Preparing | P1 |
| KDS-04 | Ready on one station only ♻ | Steak Frites: mark the Grill ticket Ready, leave the Fryer ticket | The order isn't Ready until **both** stations mark it; no serve task yet | P1 |
| KDS-05 | All ready and bump ♻ | **Start all** → **All ready** → **Bump** | Ticket turns green, then disappears from Active and appears under **Recent** | P1 |
| KDS-06 | Recall ♻ | Recent → **Recall** | Back in Active as Ready | P2 |
| KDS-07 | Lateness colours | Leave a ticket untouched | Under 8 minutes "On time" (green); 8–14 "Getting late" (amber); 15+ "Late" (red band); header chip "n late" | P2 |
| KDS-08 | New ticket arrives | Guest places an order while Kitchen is open | Ticket appears within seconds; screen readers announce "1 new ticket" | P1 |
| KDS-09 | Connection lost | DevTools Offline for 30 seconds, place an order from another browser, go Online | "Reconnecting…" (amber) while offline; afterwards the new ticket appears with no duplicates | P1 |
| KDS-10 | Refresh mid-service | Reload the kitchen page | Same tickets and states | P1 |
| KDS-11 | Two kitchen screens | Two windows, both Grill; mark Ready in one | The other updates; pressing Ready again is harmless | P2 |
| KDS-12 | Cancelled order | Staff cancels an order with a queued ticket | Ticket removed or shown Void; nothing else affected | P2 |
| KDS-13 | Long names and HTML item | Order the pork and the `<b>Bold…` items | Long name wraps (cut at 200 characters with "…"); HTML shown as text | P2 |
| KDS-14 | Inactive station ♻ | Manager deactivates Bar, then a guest orders a Craft IPA | The Bar tab disappears. Record which station shows the IPA: it must appear on at least one screen and never be lost. Reactivate Bar afterwards | P2 |

### 10.4 Notifications bell

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| NOTE-01 | Unread badge | Generate events (order, assistance, payment) | Badge shows the count, "9+" above 9 | P3 |
| NOTE-02 | Mark read | Open the bell → **Mark read** on one → **Mark all read** | Count drops; "Mark all read" disabled at 0; empty: "You're all caught up." | P3 |
| NOTE-03 | Bell for other roles | Sign in as kitchen@ and as cashier@ | The bell is present and lists this location's events; **Mark read** works | P3 |

---

## 11. Management screens

### 11.1 Menu

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| AMENU-01 | Overview | manager@ → Menu | Tiles: Categories, Menu items, "Unavailable (86)" = 1 (red), "Allergens unverified" > 0 (amber); "Live menu: version N" | P2 |
| AMENU-02 | Draft vs live ♻ | Add item "Test Pie" $7.00 to Desserts → check guest menu → **Publish menu** → check again | Not visible before publishing; visible after; "Published version N (… items). Guests now see this menu." | P1 |
| AMENU-03 | 86 is immediate ♻ | **86 item** on Lemon Tart (no publish) | Guest sees it unavailable within about 60 seconds; **Un-86** restores it | P1 |
| AMENU-04 | Item validation | New item: blank name; price `abc`, `12.345`, `-1`; name 161 characters | "Name, category and a valid price are required." / "Enter an amount like 12.50"; a long name gives a clear error | P2 |
| AMENU-05 | Duplicate names | New item "Lemon Tart" in Desserts; new category "desserts" | "Menu item named 'Lemon Tart' already exists here" / "Category named 'desserts' already exists here" | P2 |
| AMENU-06 | Delete a category with items | Delete "Drinks" | "This category still has items. Move or delete them first." | P2 |
| AMENU-07 | Delete stays live until publish ♻ | Delete Espresso (draft) without publishing | Guests can still order Espresso until you publish | P2 |
| AMENU-08 | Inactive category | Edit "Brunch (hidden)" → Active → Publish | Eggs Benedict now visible to guests; untick again and publish to hide | P2 |
| AMENU-09 | Option groups | New group "Sauce" min 2 max 1; min 0 max 51 | "Minimum cannot exceed maximum" / "Maximum must be between 1 and 50"; Save disabled | P2 |
| AMENU-10 | Publish blocked | Attach an empty group to an item → Publish | "The menu could not be published:" with "group has no options" | P2 |
| AMENU-11 | Price change history | Change the burger price, publish, then check an old order | Old orders and bills keep their original price; new orders use the new price | P1 |
| AMENU-12 | Stations | New station "Pastry"; rename; make default; deactivate a non-default | Works; the default can't be deactivated ("The default station cannot be deactivated"); duplicate name "A station with this name already exists" | P2 |
| AMENU-13 | Allergen verification | Tick "Allergen information verified" on Mystery Bread, publish | Guest sheet now shows the verified wording | P2 |
| AMENU-14 | Image URL | Set `http://…` (not https), then a valid https image | http is refused; https shows on the guest card; a broken https URL falls back to the icon | P3 |
| AMENU-15 | Versions list | Publish twice | "Published versions" lists each with item count; the newest is "Live" | P3 |

### 11.2 Tables & QR

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| ATBL-01 | Create table ♻ | **New table** "T11", 4 seats | Listed; **QR code** shows the card and a link; the link opens "Table T11" | P1 |
| ATBL-02 | Label rules | Labels: blank; `-T`; `T 1!`; 41 characters; an existing "T1" | Refused: pattern/length errors; "A table labelled 'T1' already exists" | P2 |
| ATBL-03 | Seats rules | 0, -1, 2.5, 101 | "Enter a whole number of seats"; 101 is refused by the server | P3 |
| ATBL-04 | Print view | Print icon on T1 | Print page with "Only the card below is printed."; browser print preview shows only the card | P2 |
| ATBL-05 | Copy link | **Copy link** | Button shows "Copied"; the pasted link works | P3 |
| ATBL-06 | Rotate QR ♻ | Rotate T11 → **Rotate code** | Warning text; the old link fails (QR-05); a guest already seated keeps their session | P1 |
| ATBL-07 | No delete | Look for a delete action | None exists (tables can't be deleted; use Out of service) | P3 |

### 11.3 Payments

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| APAY-01 | List | manager@ → Payments | 5 seeded payments (online, cash, card terminal) with amount, tip, refunded; status filter works; "Refresh" works | P2 |
| APAY-02 | Details | Open the T6 online payment | Amount, tip, provider reference, "Initiated by: Guest (table QR)", Refunds table showing $18.95 | P2 |
| APAY-03 | Partial refund ♻ | Refund… → $5.00, reason "Cold fries" → Continue → **Confirm refund of $5.00** | Status "Partially refunded"; Reports refunds +$5.00 | P1 |
| APAY-04 | Refund limits | Refund more than the refundable amount; $0; empty reason; reason of only spaces | "Enter up to $…"; reason required; spaces-only is refused | P1 |
| APAY-05 | Full refund ♻ | Refund the remaining amount | Status "Refunded"; **Refund…** disappears | P2 |
| APAY-06 | Record cash ♻ | cashier@ → **Record cash / terminal payment** → pick T7's bill → amount prefilled → Cash → **Confirm payment received** | "Recorded $37.02 (Cash) …"; T7 becomes **Paid – clear table**; guest's bill shows Paid | P1 |
| APAY-07 | Manual payment limits | More than the balance; tip greater than amount; amount 0 | "Amount exceeds the bill balance still payable" / "Tip must be ≤ amount" / "Enter an amount" | P1 |
| APAY-08 | Tips not allowed (Riverside) | Record a manual payment with a tip on a Riverside bill | "Tips are not enabled for this bill" | P2 |
| APAY-09 | Double confirmation | Double-click **Confirm payment received** | Exactly one payment | P1 |
| APAY-10 | Reconciliation | Compare provider vs internal for today | Provider cards, manual collections by method, "No mismatches for …" (or a listed mismatch); **Save run** works for manager | P2 |
| APAY-11 | Pagination | With more than 50 payments | "1–50 of N", Next/Previous | P3 |

### 11.4 Reports

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| REP-01 | Seed-day figures | manager@ → Reports → today | Matches section 1.3: Collected $798.84, Tips $100.47, Refunds $18.95, Net $779.89, Bills settled 5, Cancelled orders 1 | P1 |
| REP-02 | Figures follow activity | Complete GJ-01, re-run | Orders, sales, payments and tips increase by exactly that visit's amounts within seconds | P1 |
| REP-03 | Date range validation | To before From | "“To” must be on or after “From”"; **Run report** disabled | P2 |
| REP-04 | Very long range | Pick a range over 366 days | Refused with "range must be at most 366 days" | P3 |
| REP-05 | Multi-day table | Range yesterday–today | Per-day table appears | P3 |
| REP-06 | Item mix | Today | Bars sorted by quantity; HTML item shown as text | P2 |
| REP-07 | Service times | Today | Rows Submitted → ready, Ready → served, etc.; "—" where there is no data | P3 |
| REP-08 | Location-specific | multi@ switches to Riverside | Riverside's own figures, in its timezone | P1 |
| REP-09 | Metric definitions | Open "Metric definitions" | Definitions listed; readable on phone | P3 |

### 11.5 Users (admin only)

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| USR-01 | List | admin@ → Users | All staff with roles per location, status, "Must change password" for newhire@, "Deactivated" for former@ | P2 |
| USR-02 | Create user ♻ | New user: email, name, temp password, role server at Main Street | Created with "Must change password"; first sign-in forces a change (AUTH-08) | P1 |
| USR-03 | Create validation | Email without @; password 9 characters; no role | Save disabled until fixed | P2 |
| USR-04 | All-locations role | Tick "Apply these roles to all locations" | User sees every location | P2 |
| USR-05 | Reset password ♻ | Reset for cashier@ | "Password reset. The user is signed out everywhere …"; the old password fails | P1 |
| USR-06 | Can't act on yourself | On your own row | No Deactivate; resetting your own password is refused ("Use the change-password endpoint …"); see KI-03 for editing your own name | P2 |
| USR-07 | Reactivate | Reactivate former@ | They can sign in with DemoFormer#2026 | P2 |

### 11.6 Settings

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| SET-01 | Save and version ♻ | Change the tip choices to `12, 18, 25` → **Save settings** | "Settings saved …"; the version number increases; new bills use them (BILL-16) | P1 |
| SET-02 | Field validation | Tips `5,10,15,20,25,30`; tips `10, abc`; tax percent `101`; category `Food Tax`; remove "standard"; service charge `51`; cancel window 4000; currency `usd` | "Up to 5 tip options" / "Whole percentages …" / "Percent 0–100 …" / "Category: lowercase letters, digits, underscore" / "Add a tax rate with category “standard”." / "0–50 …"; Save shows "Fix the highlighted fields to save." | P2 |
| SET-03 | Timezone | Enter `Mars/Olympus` | Refused: unknown timezone | P2 |
| SET-04 | Two managers at once | Open Settings in two windows; save in A, then save in B | B: "Someone else changed these settings since you opened the page. Reload the latest settings and re-apply your changes." | P1 |
| SET-05 | Switch to manual acceptance ♻ | Main Street → Manual → save → guest orders | Behaves like SORD-05 | P1 |
| SET-06 | Disable splitting ♻ | Split bill → Disabled | New guest bills show no split option | P2 |
| SET-07 | Turn off shared sessions ♻ | Untick Shared table sessions | A second phone gets "This table is already in use" | P2 |
| SET-08 | Pay before preparation | Choose "Before preparation (not supported yet)" → save → guest orders | Hint warns it isn't supported; guest gets "Please order with staff". **Set it back afterwards** | P2 |
| SET-09 | Service charge | Set 10% at Main Street; new bill | "Service charge" row; total includes it | P2 |
| SET-10 | Prices include tax | Tick it; new bill | "Tax (included)"; total equals subtotal (+ service charge) | P2 |
| SET-11 | Restaurant profile | admin@: edit name, phone, email `bad`, description → **Save profile** | Invalid email refused; valid saves "Profile saved." | P3 |

---

## 12. End-to-end journeys

Run each journey with separate windows for each person. They match the mandatory journeys in `CLAUDE.md` §12.5.

| ID | Journey | Steps | Expected | P |
|---|---|---|---|---|
| GJ-01 | Full visit, Main Street ♻ | Guest T1: options + note → send → kitchen Start/Ready → server Mark served → guest requests bill → 15% tip → Approve → Floor Vacate → Start cleaning → Cleaning done → Reports | Every step updates live on the other screens; the bill matches the worked example; Reports +1 payment including the tip; T1 Available | P1 |
| GJ-02 | Full visit, Riverside ♻ | Guest R1 (one phone) → multi@ accepts the order → kitchen → serve → bill (no tips, no split, service charge, tax included) → Approve → clear | All Riverside rules apply; figures appear only in Riverside reports | P1 |
| GJ-03 | Group of four, split ♻ | Two phones at T1 order separately → request bill → split 4 → four payments (one declined, then retried) | Balance falls with each payment; settled after the 4th; table Paid – clear table | P1 |
| GJ-04 | Online payment fails, cash fallback ♻ | Guest Declines; then cashier records cash for the balance | Bill settled; payment list shows one Failed online and one Cash | P1 |
| GJ-05 | New dish to first sale ♻ | Manager creates "Seasonal Tart" + publishes → guest orders → kitchen → served → paid → Reports item mix | The new dish appears on every screen and in Item mix | P1 |
| GJ-06 | New table to first guest ♻ | Manager creates T12 → opens print view → guest opens the link → orders | Works end to end | P1 |
| GJ-07 | Complaint and refund ♻ | Guest calls staff "Problem with order" → staff clears → manager refunds one dish after payment | Assistance trail, refund visible in Payments and Reports | P1 |
| GJ-08 | Rush hour (15 minutes) | 3+ guest windows ordering repeatedly; one kitchen screen; one floor screen | No lost or duplicate tickets; lateness colours behave; no errors in the browser console | P2 |

---

## 13. Cross-cutting checks

### 13.1 Reliability and live updates

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| REL-01 | API down | Stop the API while Floor, Kitchen and a guest page are open; restart after 1 minute | Pages show errors such as "Can't reach the server …" or "Connection problem" without crashing; they recover on their own after the restart | P1 |
| REL-02 | Phone goes offline and back | Guest goes offline for 1 minute while the kitchen readies the order | On reconnect the status is current | P2 |
| REL-03 | Tab in the background | Leave Kitchen in a background tab for 5 minutes, then return | Refreshes immediately on return | P2 |
| REL-04 | Many tabs | Open the same staff page in 5 tabs | All stay live; acting in one updates the rest | P3 |

### 13.2 Security (from the browser)

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| SEC-01 | HTML and script in every text field | Use `<img src=x onerror=alert(1)>` as an item name, table label (refused by the pattern), note, refund reason, cancel reason, user name and profile description | Shown as text everywhere; never a pop-up | P1 |
| SEC-02 | Staff pages without signing in | Incognito: `/staff`, `/kitchen`, `/admin/*` | Sign-in page | P1 |
| SEC-03 | Guest can't reach staff data | With only a table session, open `/staff/orders` | Sign-in page | P1 |
| SEC-04 | Another table's payment | Copy a payment status URL from T1 and open it from a T3 session | Not found; no amounts shown | P1 |
| SEC-05 | Page framing blocked | DevTools → Network → document response headers | `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` | P2 |
| SEC-06 | Cookies | DevTools → Application → Cookies | Staff and table cookies are HttpOnly (except the CSRF cookies) and SameSite=Lax | P2 |
| SEC-07 | No card data | Walk through payment | The app never asks for card numbers; the sandbox says not to enter any | P1 |

### 13.3 Layout, accessibility and browsers

| ID | Scenario | Steps | Expected | P |
|---|---|---|---|---|
| UX-01 | Phone sizes | Guest pages at 320, 390 and 430 px wide | No horizontal scrolling; bottom bar doesn't hide content; buttons at least about 44 px | P2 |
| UX-02 | Staff on tablet and phone | Floor, Tasks and Orders at 768 and 390 px | Sidebar becomes a top bar; everything reachable | P2 |
| UX-03 | Keyboard only | Tab through sign-in, guest menu, item sheet, cart and kitchen | Visible focus ring; dialogs trap focus and close with Esc; every action reachable | P2 |
| UX-04 | Screen reader | VoiceOver: guest menu → add → cart → send | Buttons have meaningful names ("Increase quantity", "Remove Craft IPA", "Cart (3 items)") | P2 |
| UX-05 | 200% zoom | Browser zoom 200% on guest and staff pages | Usable, no clipped text | P3 |
| UX-06 | Reduced motion | macOS "Reduce motion" on | Animations stop; nothing breaks | P3 |
| UX-07 | Safari and Firefox | Repeat GJ-01 quickly | Same behaviour | P2 |
| UX-08 | Printing | Print a table QR card | Only the card prints, readable in black and white | P3 |
| UX-09 | Money and time formats | Compare Main Street vs Riverside screens | Times in each location's timezone; money as $x.xx | P2 |

---

## 14. Known issues and gaps found while writing this plan

These come from reading the code. Each is listed with the behaviour you should see today. Confirm it during testing and raise or close it as a bug. Rows marked **Fixed** describe the old behaviour: retest them and expect it to be gone.

| ID | Area | What happens today | Suggested severity | Status |
|---|---|---|---|---|
| KI-01 | Tasks | Completing a **Serve order** task does not mark the order served. The order stays READY, so the guest never sees "Served" and the table doesn't move to Dining. Staff must also press **Mark served** in Orders | High | Fixed in QA round 2: retest |
| KI-02 | Billing | There is **no screen to apply a discount**, even for cashiers and managers who are allowed to. Discounts exist only through the API | Medium | Open |
| KI-03 | Users | An admin editing their **own** display name gets "You cannot change your own roles" | Low | Fixed in QA round 2: retest |
| KI-04 | Payments | **Record cash / terminal payment** lists only fully unpaid bills. A partly paid bill (after one split share) can't be chosen while other open bills exist | Medium | Fixed in QA round 2: retest |
| KI-05 | Guest orders | **Cancel order** is still shown after the 60-second window; pressing it gives "Too late to cancel" | Low | Fixed in QA round 2: retest |
| KI-06 | Guest bill | If a location allows only a custom tip (no tip percentages), the guest still sees 10/15/20% buttons | Low | Open |
| KI-07 | Floor | A table in **Payment exception** has no Vacate or Close session button, and isn't counted as occupied | Medium | Open |
| KI-08 | Staff orders | Only the newest 50 orders are shown; there is no paging. Serving is offered only for READY orders | Low | Open |
| KI-09 | Tasks | An unclaimed task has no **Complete** button; it must be claimed or started first | Low | Fixed in QA round 2: retest |
| KI-10 | Settings | "Table session idle timeout" can be saved but has no effect; guest sessions last 6 hours | Medium | Open |
| KI-11 | Payments | An abandoned checkout (guest presses Back) holds the balance for up to **35 minutes**. Paying online again in that time gives "Amount changed". Workaround: cash or terminal payment | Medium | Fixed in QA round 2: retest |
| KI-12 | Payments | **Save run** in Reconciliation is visible to servers and auditors but refused when pressed | Low | Open |
| KI-13 | Payments | The refund dialog's "Refundable" amount doesn't subtract refunds that are still pending | Low | Open |
| KI-14 | Menu | Name boxes accept 200 characters, but the server allows 120 (category) or 160 (item). The error appears only after Save | Low | Fixed in QA round 2: retest |
| KI-15 | Settings | A location manager can open the Restaurant profile but can't save it | Low | Fixed in QA round 2: retest |
| KI-16 | Guest errors | Split and tip errors are titled "Please check your order" | Low | Open |
| KI-17 | General | Rate limits reset when the API restarts and aren't shared between API servers | Info | Open |

---

## 15. Logging results and finishing

**Result log:** copy each section's table into a sheet with the extra columns Result (Pass / Fail / Blocked / N/A), Tester, Date, Browser/size, and Bug link.

**Bug template:**

```
Title:        [ID] short summary            e.g. [CART-08] double tap creates two orders
Severity:     P1 / P2 / P3
Account:      e.g. server@demo-bistro.example, Main Street
Device:       e.g. Chrome 131, 390x844
Data:         table / order number / payment reference
Steps:        1. … 2. … 3. …
Expected:     (from this plan)
Actual:       …
Evidence:     screenshot or recording; error text; time (helps find server logs)
```

**Exit criteria:**

1. All P1 cases pass, or each failure has an agreed fix or waiver.
2. At least 95% of P2 cases pass, and none of the failures touches money or security.
3. Every journey in section 12 passes on Chrome desktop and Chrome phone size.
4. Each known issue in section 14 is either fixed, or confirmed and tracked.
