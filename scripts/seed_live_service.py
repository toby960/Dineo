"""Put the demo restaurant into a realistic "mid-service" state for hands-on testing.

Run this AFTER scripts/seed_demo.py. Like the demo seed, everything goes through the
public HTTP API (customer endpoints for guests, staff endpoints for staff), so the data
is exactly what real use would produce: orders, kitchen tickets, bills, payments, tasks,
audit entries and report figures.

What it creates:
  1. Earlier today: five finished parties (ordered, cooked, served, paid, table cleaned).
     They include an online card payment with tip, cash and card-terminal payments, a
     manager discount, a partial refund and a cancelled order, so reports, payments and
     reconciliation have something to show.
  2. Right now, one table in each stage of service:
       T1  Available              free for your own end-to-end test
       T2  Guests browsing        session open, nothing ordered yet
       T3  Order just sent        ticket waiting in the kitchen queue
       T4  Cooking                tickets started on Grill / Bar
       T5  Food ready             waiting to be served (serve task on the floor)
       T6  Dining + needs help    served, dessert cooking, allergy question raised
       T7  Bill requested         waiting for the guest to pay
       T8  Paid, needs clearing   paid online, waiting for staff to clear and clean
  3. "Soup of the Day" is marked sold out (86'd).

It refuses to run twice on the same data (it would stack up duplicate orders); reset
the database and run seed_demo.py first if you want a fresh copy.

Usage:
    SMARTSERVE_API_URL=http://127.0.0.1:8100 uv run python scripts/seed_live_service.py

All data is synthetic.
"""

from __future__ import annotations

import os
import uuid
from typing import Any
from urllib.parse import urlparse

import httpx

API = os.environ.get("SMARTSERVE_API_URL", "http://127.0.0.1:8000").rstrip("/")
ADMIN = ("admin@demo-bistro.example", "DemoAdmin#2026")


def _check(res: httpx.Response, what: str) -> Any:
    if res.status_code >= 400:
        raise SystemExit(f"{what} -> {res.status_code}: {res.text[:500]}")
    return res.json() if res.content else None


class Staff:
    def __init__(self) -> None:
        self.http = httpx.Client(base_url=API, timeout=20.0)
        res = self.http.post("/api/v1/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
        if res.status_code != 200:
            raise SystemExit("Admin login failed: run scripts/seed_demo.py first.")
        self.http.headers["Authorization"] = f"Bearer {res.json()['access_token']}"
        self.loc = _check(self.http.get("/api/v1/locations"), "locations")[0]["id"]

    def get(self, path: str, **params: Any) -> Any:
        return _check(self.http.get(f"/api/v1/locations/{self.loc}{path}", params=params), f"GET {path}")

    def post(self, path: str, body: Any = None, idem: bool = False) -> Any:
        headers = {"Idempotency-Key": str(uuid.uuid4())} if idem else {}
        return _check(
            self.http.post(f"/api/v1/locations/{self.loc}{path}", json=body or {}, headers=headers),
            f"POST {path}",
        )

    def patch(self, path: str, body: Any) -> Any:
        return _check(self.http.patch(f"/api/v1/locations/{self.loc}{path}", json=body), f"PATCH {path}")

    # -- kitchen / floor helpers
    def tickets_for(self, order_number: str) -> list[dict[str, Any]]:
        return [
            t
            for t in self.get("/kitchen/tickets", view="active")["tickets"]
            if t["order_number"] == order_number
        ]

    def start_order(self, order_number: str) -> None:
        for t in self.tickets_for(order_number):
            self.post(f"/kitchen/tickets/{t['id']}/start")

    def ready_order(self, order_number: str) -> None:
        for t in self.tickets_for(order_number):
            if t["status"] != "READY":
                self.post(f"/kitchen/tickets/{t['id']}/ready")

    def serve(self, order: dict[str, Any]) -> None:
        self.ready_order(order["number"])
        self.post(f"/orders/{order['id']}/serve")

    def finish_tasks(self, table_label: str) -> None:
        """Completes the open floor tasks of a table (serve food, clear table ...)."""
        tasks = self.get("/tasks", status="open")
        items = tasks["tasks"]
        for t in items:
            if t.get("table_label") != table_label:
                continue
            for step in ("claim", "start", "complete"):
                res = self.http.post(f"/api/v1/locations/{self.loc}/tasks/{t['id']}/{step}")
                if res.status_code >= 400 and step == "complete":
                    raise SystemExit(f"complete task {t['title']} -> {res.status_code}: {res.text[:300]}")

    def clear_table(self, table: dict[str, Any]) -> None:
        self.post(f"/tables/{table['id']}/vacate")
        self.post(f"/tables/{table['id']}/cleaning/start")
        self.post(f"/tables/{table['id']}/cleaning/complete")
        self.finish_tasks(table["label"])


class Guest:
    """One guest phone at a table: authenticates with the table-session header (no cookies)."""

    def __init__(self, qr_token: str) -> None:
        self.http = httpx.Client(base_url=API, timeout=20.0)
        opened = _check(self.http.post(f"/api/v1/tables/qr/{qr_token}/sessions"), "open table session")
        self.http.cookies.clear()
        self.http.headers["X-Table-Session"] = opened["token"]
        self._menu: dict[str, dict[str, Any]] | None = None

    def menu(self) -> dict[str, dict[str, Any]]:
        if self._menu is None:
            m = _check(self.http.get("/api/v1/customer/menu"), "customer menu")
            self._menu = {i["name"]: i for c in m["categories"] for i in c["items"]}
        return self._menu

    def order(self, lines: list[tuple[str, int, list[str], str | None]]) -> dict[str, Any]:
        """lines: (item name, quantity, option names, note). Required groups get their first
        option when none of the given names belongs to them."""
        items = []
        for name, qty, opts, note in lines:
            item = self.menu()[name]
            chosen: list[str] = []
            for g in item["modifier_groups"]:
                picked = [o["id"] for o in g["options"] if o["name"] in opts]
                if not picked and g["min_select"] > 0:
                    picked = [o["id"] for o in g["options"][: g["min_select"]]]
                chosen += picked
            items.append(
                {
                    "menu_item_id": item["id"],
                    "quantity": qty,
                    "modifier_option_ids": chosen,
                    "special_instructions": note,
                }
            )
        return _check(
            self.http.post(
                "/api/v1/customer/orders",
                json={"items": items},
                headers={"Idempotency-Key": str(uuid.uuid4())},
            ),
            "submit order",
        )

    def request_bill(self) -> dict[str, Any]:
        return _check(self.http.post("/api/v1/customer/bill"), "request bill")

    def pay_online(self, tip_percent: int = 0) -> dict[str, Any]:
        bill = _check(self.http.get("/api/v1/customer/bill"), "get bill")
        tip = round(bill["subtotal_minor"] * tip_percent / 100)
        created = _check(
            self.http.post(
                "/api/v1/customer/payments",
                json={"bill_id": bill["id"], "amount_minor": bill["balance_due_minor"], "tip_minor": tip},
                headers={"Idempotency-Key": str(uuid.uuid4())},
            ),
            "start payment",
        )
        # The guest "completes" the sandbox provider page; the provider then sends a signed
        # webhook, which is what actually marks the payment as succeeded.
        ref = urlparse(created["redirect_url"]).path.rstrip("/").split("/")[-1]
        _check(
            self.http.post(
                f"/api/v1/payments/fake-provider/checkouts/{ref}/complete", json={"outcome": "approve"}
            ),
            "complete fake checkout",
        )
        return created

    def ask_for_help(self, reason: str) -> None:
        _check(self.http.post("/api/v1/customer/assistance", json={"reason": reason}), "assistance")


def money(minor: int) -> str:
    return f"${minor / 100:,.2f}"


def main() -> None:
    staff = Staff()
    if staff.get("/orders", limit=1)["total"] > 0:
        raise SystemExit(
            "This restaurant already has orders. Reset the database and run seed_demo.py first;\n"
            "running this twice would stack duplicate orders on the same tables."
        )
    tables = {t["label"]: t for t in staff.get("/tables")}
    qr = {
        label: urlparse(staff.get(f"/tables/{t['id']}/qr")["url"]).path.split("/")[-1]
        for label, t in tables.items()
    }

    # ------------------------------------------------------------ earlier today
    print("Earlier today (finished parties):")

    # 1. Couple at T1 paid online with an 18%-ish tip.
    g = Guest(qr["T1"])
    o = g.order(
        [
            ("Bistro Burger", 1, ["Medium", "Smoked bacon"], None),
            ("Grilled Salmon", 1, [], None),
            ("House Lemonade", 2, [], None),
        ]
    )
    staff.serve(o)
    g.request_bill()
    g.pay_online(tip_percent=20)
    staff.clear_table(tables["T1"])
    print(f"  T1  order {o['number']}: paid online with 20% tip, table cleaned")

    # 2. Family of four at T3 paid cash at the counter.
    g = Guest(qr["T3"])
    o = g.order(
        [
            ("Steak Frites", 2, ["Medium rare"], None),
            ("Wild Mushroom Risotto", 1, [], None),
            ("Truffle Fries", 1, ["Garlic aioli"], None),
            ("Craft IPA", 2, [], None),
        ]
    )
    staff.serve(o)
    o2 = g.order([("Chocolate Fondant", 2, [], None), ("Espresso", 2, [], None)])
    staff.serve(o2)
    bill = g.request_bill()
    staff.post(
        f"/bills/{bill['id']}/manual-payments",
        {"amount_minor": bill["balance_due_minor"], "tip_minor": 1500, "method": "cash"},
        idem=True,
    )
    staff.clear_table(tables["T3"])
    print(f"  T3  orders {o['number']}, {o2['number']}: paid cash ({money(bill['total_minor'])} + $15 tip)")

    # 3. T4: a regular got a 10% manager discount, paid on the card terminal.
    g = Guest(qr["T4"])
    o = g.order(
        [("Crispy Calamari", 1, [], None), ("Steak Frites", 1, ["Medium"], None), ("Lemon Tart", 1, [], None)]
    )
    staff.serve(o)
    bill = g.request_bill()
    bill = staff.post(
        f"/bills/{bill['id']}/discounts",
        {"kind": "percent", "percent": "10", "reason": "Regular guest courtesy"},
    )
    staff.post(
        f"/bills/{bill['id']}/manual-payments",
        {"amount_minor": bill["balance_due_minor"], "tip_minor": 800, "method": "external_terminal"},
        idem=True,
    )
    staff.clear_table(tables["T4"])
    print(f"  T4  order {o['number']}: 10% discount, paid on card terminal")

    # 4. T6: a party of six; one item came out wrong and was partly refunded after paying.
    g = Guest(qr["T6"])
    o = g.order(
        [
            ("Bistro Burger", 3, ["Medium", "Aged cheddar"], None),
            ("Grilled Salmon", 2, [], None),
            ("Burrata & Heirloom Tomato", 1, [], None),
            ("Craft IPA", 4, [], None),
            ("House Lemonade", 2, [], None),
        ]
    )
    staff.serve(o)
    g.request_bill()
    paid = g.pay_online(tip_percent=15)
    staff.post(
        f"/payments/{paid['payment_id']}/refunds",
        {"amount_minor": 1895, "reason": "Burger overcooked, refunded at guest's request"},
        idem=True,
    )
    staff.clear_table(tables["T6"])
    print(f"  T6  order {o['number']}: paid online, then a {money(1895)} partial refund")

    # 5. T2: guests ordered, then cancelled and left; nothing to pay.
    g = Guest(qr["T2"])
    o = g.order([("Craft IPA", 2, [], None)])
    staff.post(f"/orders/{o['id']}/cancel", {"reason": "Guests changed their mind and left"})
    staff.post(f"/tables/{tables['T2']['id']}/session/close", {"reason": "Guests left without ordering"})
    staff.finish_tasks("T2")
    print(f"  T2  order {o['number']}: cancelled, session closed")

    # ------------------------------------------------------------ right now
    print("\nRight now (live service):")
    soup = staff.get("/menu/draft")
    soup_id = next(i["id"] for c in soup["categories"] for i in c["items"] if i["name"] == "Soup of the Day")
    staff.patch(f"/menu/items/{soup_id}/availability", {"is_available": False})
    print("  Soup of the Day marked sold out")

    Guest(qr["T2"])  # browsing, nothing ordered yet
    print("  T2  guests browsing the menu")

    g = Guest(qr["T3"])
    o = g.order(
        [
            ("Bistro Burger", 2, ["Medium rare", "Smoked bacon"], "No pickles on one burger please"),
            ("Truffle Fries", 1, ["Chipotle mayo"], None),
            ("House Lemonade", 2, [], None),
        ]
    )
    print(f"  T3  order {o['number']} just sent to the kitchen")

    g = Guest(qr["T4"])
    o = g.order(
        [
            ("Steak Frites", 1, ["Rare"], None),
            ("Grilled Salmon", 1, [], "Sauce on the side"),
            ("Craft IPA", 2, [], None),
        ]
    )
    staff.start_order(o["number"])
    print(f"  T4  order {o['number']} cooking")

    g = Guest(qr["T5"])
    o = g.order([("Crispy Calamari", 1, ["Garlic aioli"], None), ("Burrata & Heirloom Tomato", 1, [], None)])
    staff.ready_order(o["number"])
    print(f"  T5  order {o['number']} ready to serve")

    g = Guest(qr["T6"])
    o = g.order(
        [
            ("Wild Mushroom Risotto", 2, [], None),
            ("Bistro Burger", 2, ["Well done"], None),
            ("Truffle Fries", 2, [], None),
            ("House Lemonade", 4, [], None),
        ]
    )
    staff.serve(o)
    o2 = g.order([("Chocolate Fondant", 2, [], None), ("Lemon Tart", 2, [], "One with a birthday candle")])
    staff.start_order(o2["number"])
    g.ask_for_help("allergy_question")
    print(f"  T6  dining (order {o['number']} served, dessert {o2['number']} cooking), asked about allergies")

    g = Guest(qr["T7"])
    o = g.order([("Grilled Salmon", 1, [], None), ("Espresso", 2, [], None)])
    staff.serve(o)
    bill = g.request_bill()
    staff.finish_tasks("T7")
    print(f"  T7  bill requested: {money(bill['total_minor'])} waiting to be paid")

    g = Guest(qr["T8"])
    o = g.order(
        [
            ("Steak Frites", 3, ["Medium"], None),
            ("Bistro Burger", 3, ["Medium", "Avocado"], None),
            ("Truffle Fries", 2, [], None),
            ("Craft IPA", 6, [], None),
        ]
    )
    staff.serve(o)
    g.request_bill()
    g.pay_online(tip_percent=18)
    staff.finish_tasks("T8")  # the serve task; the clearing task stays open for you
    print(f"  T8  order {o['number']}: paid online, waiting to be cleared")

    print("\nTable states now:")
    for t in sorted(staff.get("/tables"), key=lambda t: (len(t["label"]), t["label"])):
        help_flag = "  (needs help)" if t["assistance_requested"] else ""
        print(f"  {t['label']:3} {t['status']}{help_flag}")


if __name__ == "__main__":
    main()
