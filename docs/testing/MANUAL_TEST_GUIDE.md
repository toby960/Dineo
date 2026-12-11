# Hands-on test guide: SmartServe AI demo restaurant

This guide walks you through testing SmartServe the way real people would use it:
guests ordering from their table, the kitchen cooking, servers on the floor, a cashier
taking payment and a manager watching the numbers.

Each scenario lists what to do and what you should see. If what you see is different,
note it with the bug template at the end.

---

For a full, case-by-case test plan with edge cases, see `UI_TEST_PLAN.md`.

## 1. Before you start

### Open the app

| What | Where |
|---|---|
| Staff sign-in | http://localhost:3000/login |
| Guest table pages | Get them from **Tables & QR** (see below) |

Table links change every time the database is reset. To find the current links, sign in
as the manager and open **Tables & QR**. Each table card has a copy-link button and a
printable QR card.

### Staff accounts

All accounts are fake demo accounts for local testing only.

| Role | Email | Password | What they can open |
|---|---|---|---|
| Admin | admin@demo-bistro.example | DemoAdmin#2026 | Everything |
| Manager | manager@demo-bistro.example | DemoManager#2026 | Everything except **Users** |
| Kitchen | kitchen@demo-bistro.example | DemoKitchen#2026 | Kitchen, Orders, Menu (sold-out switch only) |
| Server | server@demo-bistro.example | DemoServer#2026 | Floor, Orders, Tasks, Payments (view) |
| Cashier | cashier@demo-bistro.example | DemoCashier#2026 | Floor, Orders, Tasks, Payments (record cash and card) |

### Tips for testing like real people

- **Use several browser windows at once.** Put the kitchen in one window, the floor in
  another and a guest table in a third. You will see changes arrive live without refreshing.
- **Use a private or incognito window for each extra person.** One browser profile holds
  one staff sign-in and one guest table at a time.
- **See the guest screens at phone size.** In Chrome, open DevTools (Cmd+Option+I) and
  click the phone icon (device toolbar). Choose an iPhone or Pixel.
- **Two guests at one table:** open the same table link in a normal window and in an
  incognito window. Both people share the same order and bill.

---

## 2. What the demo data contains

The restaurant is **Demo Bistro — Main Street** (New York time, US dollars, 8.875% sales
tax, tips of 10, 15 or 20%).

**Menu:** 13 dishes in Starters, Mains, Desserts and Drinks.

- **Options to choose:** some dishes ask for choices. The burger and steak need a
  doneness. The burger has paid add-ons such as bacon and avocado. Fries and calamari
  offer dipping sauces.
- **Allergens:** most dishes list verified allergens. Truffle Fries and Soup of the Day
  deliberately have *unverified* allergen information.
- **Sold out:** **Soup of the Day** is marked sold out.

**Kitchen stations:** Grill, Fryer and Bar. Each dish goes to the right station.

**Earlier today:** five parties have already eaten and left.

| Table | What happened |
|---|---|
| T1 | Couple paid online with a 20% tip |
| T3 | Family of four ordered twice (mains, then dessert) and paid **cash** with a $15 tip |
| T4 | Regular guest got a **10% manager discount** and paid on the **card terminal** |
| T6 | Party of six paid online; then a burger was **refunded** ($18.95) |
| T2 | Guests ordered drinks, **cancelled** and left |

**Right now:** a service is in progress, with one table at each stage.

| Table | Status you'll see | What's going on |
|---|---|---|
| T1 | Available | Free. Use it for your own full test (scenario A) |
| T2 | Session open | Guests are browsing but haven't ordered |
| T3 | Ordering | Order just sent: 2 burgers (one "no pickles"), fries and lemonades. Waiting in the kitchen queue |
| T4 | Ordering | Steak, salmon ("sauce on the side") and 2 IPAs. **Cooking** now |
| T5 | Ordering | Calamari and burrata. **Ready**, waiting to be served |
| T6 | Active dining, **needs help** | Mains served, desserts cooking (one with a birthday candle). Guests asked an **allergy question** |
| T7 | Payment pending | Guests asked for the bill ($37.02) and haven't paid yet |
| T8 | Paid, awaiting clearance | Party of eight paid online. Staff now need to clear and clean the table |

**Expected report figures for today** (before you add anything):

| Figure | Value |
|---|---|
| Payments | 5 |
| Bills settled | 5, totalling $698.37 |
| Tips | $100.47 |
| Collected | $798.84 |
| Refunds | 1, $18.95 |
| Net collected | $779.89 |

These are the figures on **Reports**, filtered to today's date. They change as you
complete the scenarios below.

---

## 3. Scenarios

Work through them in order the first time; after that, any order works.

### Scenario A: a guest's full visit (T1)

*Plays: a guest on their phone. Watch with the manager in a second window.*

1. Open the **T1** guest link at phone size.
   - [ ] A dark header shows "Demo Bistro — Main Street" and "Table T1".
2. Browse the menu.
   - [ ] The category bar stays visible while you scroll.
   - [ ] Searching for "salmon" finds Grilled Salmon.
   - [ ] **Soup of the Day** shows as unavailable and can't be added.
   - [ ] Allergens and dietary labels (vegetarian, gluten-free …) are shown on dishes.
3. Open **Bistro Burger**.
   - [ ] You must pick a doneness before the add button works.
   - [ ] Adding Smoked bacon (+$2.50) and Avocado (+$2.00) updates the price on the
     **Add · $…** button.
   - [ ] You can't pick more than 3 add-ons.
   - [ ] Type a note such as "No onions" and add 2 burgers.
4. Add a **Craft IPA** and **Truffle Fries** with a dipping sauce.
5. Open **Cart**.
   - [ ] The cart count on the bottom bar matches.
   - [ ] Each line shows its options and the note.
   - [ ] Changing quantities updates the totals.
6. Tap **Send order to kitchen**.
   - [ ] You land on **Orders** with an order number and a progress line.
   - [ ] In the manager's **Kitchen** window, new tickets appear on Grill, Fryer and Bar
     within a few seconds without refreshing.
   - [ ] In the **Floor** window, T1 changes from Available to Ordering.
7. Play the kitchen: on the **Kitchen** screen, press **Start** on each T1 ticket, then
   **Ready**.
   - [ ] The guest's order progress moves forward live.
8. Play the server: on **Orders**, press **Mark served** on the T1 order.
9. As the guest, tap **Request bill** and confirm.
   - [ ] The itemised receipt matches what you ordered.
   - [ ] Tax is 8.875% of the subtotal.
   - [ ] You can no longer send new orders from this table.
10. Pick a 15% tip and tap **Pay $…**.
    - [ ] You reach the "TEST PAYMENT PROVIDER" sandbox checkout page.
11. Tap **Approve**.
    - [ ] Back in the app, the page shows "Confirming payment…", then "Payment confirmed".
    - [ ] On the Floor, T1 is now *Paid, awaiting clearance*.
12. Clear the table on the Floor: **Vacate** → **Start cleaning** → **Cleaning done**.
    - [ ] T1 returns to Available.
    - [ ] Reports show one more payment, and the tip is included.

### Scenario B: kitchen rush (T3, T4, T6)

*Plays: the kitchen. Sign in as **kitchen@…**.*

1. Open **Kitchen**.
   - [ ] T3's tickets are waiting.
   - [ ] T4's tickets and T6's desserts are already cooking.
   - [ ] Special notes ("No pickles on one burger please", "Sauce on the side",
     "One with a birthday candle") are clearly visible.
2. Use the station filter to show only **Grill**.
   - [ ] Only grill tickets remain.
3. On T3, start a single item instead of the whole ticket.
   - [ ] Only that item changes; the others on the ticket stay as they were.
4. Finish T3 and T4 with **Start all** → **All ready** (or **Ready** per ticket).
   - [ ] Ready tickets turn green.
   - [ ] **Bump** removes them from the active view.
   - [ ] They appear under **Recent**, and can be recalled from there.
5. Leave a ticket untouched for several minutes.
   - [ ] Its timer turns amber, then red.
6. Refresh the page, or switch Wi-Fi off and on.
   - [ ] All tickets are still there.
7. Check what a kitchen account can't do.
   - [ ] The menu offers only the sold-out switch; you can't edit prices.
   - [ ] There's no access to payments or reports.

### Scenario C: front of house (T5, T6, T8)

*Plays: a server. Sign in as **server@…**.*

1. Open **Floor**.
   - [ ] The occupancy summary at the top adds up.
   - [ ] T6 has a red **needs help** callout.
   - [ ] T8 shows *Paid, awaiting clearance*.
2. **T5 food is ready:** open **Orders** and press **Mark served** on T5's order.
   - [ ] The order moves to Served, T5 becomes Dining, and the "Serve order … for table
     T5" task closes by itself.
   - [ ] Note: completing that task in **Tasks** does *not* mark the order served (known
     issue KI-01 in `UI_TEST_PLAN.md`).
   - [ ] The task leaves the Open list.
3. **T6 allergy question:** on the Floor card, tap **Clear assistance**.
   - [ ] The red callout disappears.
   - [ ] The "Assist table T6" task can be completed in **Tasks**.
4. **T8 needs clearing:** **Vacate** → **Start cleaning** → **Cleaning done**.
   - [ ] T8 becomes Available.
5. **Try a table that hasn't paid:** tap **Vacate** on T7 and read the warning.
   - [ ] It warns that the table has not finished paying. Cancel; don't confirm.
6. **Bell icon:** open the notifications.
   - [ ] Recent events are listed, such as orders ready and help requests.

### Scenario D: taking payment (T7)

*Plays: a cashier. Sign in as **cashier@…**. T7 has asked for the bill.*

Choose one way to pay:

- **The guest pays on their phone.** Open the T7 guest link. The bill is already
  requested, so you can go straight to tip and pay.
- **The guest pays cash at the counter.** Go to **Payments** → **Record cash / terminal
  payment**, pick T7's bill, and record the full amount as cash.

What you should see:

- [ ] Either way, T7 moves to *Paid, awaiting clearance*.
- [ ] The bill shows as settled.
- [ ] Recording more than the balance due is refused or clearly flagged.
- [ ] As cashier, you **can't** issue refunds. That needs a manager.

### Scenario E: manager's day (sign in as **manager@…**)

1. **Reports:** set today's date.
   - [ ] The figures match the table in section 2, plus anything you've paid since.
   - [ ] Items sold and service times have data.
2. **Payments:** find T6's earlier online payment.
   - [ ] It shows the $18.95 refund.
   - [ ] Issue another small refund with a reason. It is recorded.
   - [ ] You can't refund more than was paid.
3. **Sold out live:** on **Menu**, tap **86 item** on Grilled Salmon.
   - [ ] On a guest table page, salmon becomes unavailable without a menu publish.
   - [ ] Tap **Un-86** and it comes back.
4. **Change the menu:** add a new dessert with a price and allergens.
   - [ ] Guests don't see it until you press **Publish menu**.
   - [ ] After publishing, guests see it.
5. **Tables & QR:** create a new table "T9".
   - [ ] Open its printable QR card.
   - [ ] Open its guest link and confirm it says "Table T9".
   - [ ] **Rotate code**, then try the *old* link. It no longer works.
6. **Settings:** change the tip choices to 12/18/25 and save.
   - [ ] The next bill a guest opens shows the new choices.
7. **Users:** sign in as **admin@…** and add a new server.
   - [ ] They get a temporary password.
   - [ ] On first sign-in they're asked to change it.

### Scenario F: things that should *not* work

These checks confirm the app protects itself.

- [ ] **Decline the payment.** On the sandbox checkout, tap **Decline**. The bill stays
  unpaid and you can try again.
- [ ] **Back out of checkout.** Start a payment, then use the browser Back button instead
  of Approve or Decline. The bill must not show as paid; only a confirmed payment counts.
- [ ] **Double-tap Send.** Double-click **Send order to kitchen** quickly. Only one order
  is created.
- [ ] **Ordering after the bill.** After **Request bill**, the menu shows ordering as
  closed.
- [ ] **Sold out while ordering.** Put an item in a guest's cart, mark it sold out as the
  manager, then send the order. It is refused with a clear "no longer available" message,
  and **Remove unavailable items** fixes the cart.
- [ ] **Fake table link.** Change a few letters of a table link. You get a friendly
  "not valid" page and no other table's data.
- [ ] **Staff page without signing in.** Open http://localhost:3000/staff in a fresh
  incognito window. You're sent to the sign-in page.
- [ ] **Wrong role.** As the kitchen account, type http://localhost:3000/admin/reports in
  the address bar. Access is refused.

### Scenario G: a whole evening (free play)

Get 2–3 people, or several windows, and run a mini service for 15 minutes. One person is
the kitchen, one is the floor, and the rest are guests at T1, T2 and a new T9. Guests
order in two rounds (mains, then desserts), call staff once, split the bill
(**Split bill** → **Split equally**), and pay in separate shares.

At the end, check:

- [ ] Every table is back to Available.
- [ ] Reports add up.
- [ ] No ticket is stuck in the kitchen.

---

## 4. Reporting a problem

Copy this for each issue:

```
Title:        <short summary>
Who:          <guest / kitchen / server / cashier / manager>, <phone or desktop size>
Table/order:  <e.g. T4, order 0008>
Steps:        1. … 2. … 3. …
Expected:     …
Actual:       …
Screenshot:   <attach>
Time:         <approx. time, helps find it in the logs>
```

Server logs that help with debugging:

- API: `/private/tmp/claude-501/s/934787845668/scratchpad/api.log`, or the terminal running
  `make api`
- Web: the terminal running `pnpm dev`

---

## 5. Reset to a fresh demo

Do this when you want the exact starting state described in section 2 again. **It deletes
all local data** in the SmartServe development database (the `smartserve-pg` container
only).

```bash
# 1. Stop the API server, then recreate the database
docker exec smartserve-pg psql -U smartserve -d postgres \
  -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='smartserve' AND pid<>pg_backend_pid();" \
  -c "DROP DATABASE smartserve;" -c "CREATE DATABASE smartserve OWNER smartserve;"

# 2. Create the tables
set -a; . ./.env; set +a
make migrate

# 3. Start the API again (this checkout uses port 8100), then seed
make seed        # restaurant, menu, staff, tables
make seed-live   # earlier-today history + one table at each stage of service
```

`make seed` and `make seed-live` talk to the API at `SMARTSERVE_API_URL`. Set
`SMARTSERVE_API_URL=http://127.0.0.1:8100` if your API isn't on the default port 8000.

`make seed-live` refuses to run if the restaurant already has orders, so you can't
accidentally double the data.

Both scripts print the new table links when they finish.
