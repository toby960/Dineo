"""Seed a demo restaurant ("Demo Bistro") through the public HTTP API.

Everything goes through the API (no direct DB access), so the seed exercises the same
validation, audit and events as real use. Safe to re-run: each step checks what already
exists and only creates what is missing; if the tenant already exists it just prints the
logins and table URLs.

Usage (API running on :8000 with SMARTSERVE_BOOTSTRAP_TOKEN set):
    SMARTSERVE_BOOTSTRAP_TOKEN=dev-bootstrap-token uv run python scripts/seed_demo.py
Options via env: SMARTSERVE_API_URL (default http://127.0.0.1:8000).

All data is synthetic. Demo passwords are for local development only.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

API = os.environ.get("SMARTSERVE_API_URL", "http://127.0.0.1:8000").rstrip("/")
BOOTSTRAP = os.environ.get("SMARTSERVE_BOOTSTRAP_TOKEN", "")

TENANT = "Demo Bistro"
LOCATION = "Demo Bistro — Main Street"
DOMAIN = "demo-bistro.example"  # reserved example domain; no real mailboxes

ADMIN = {"email": f"admin@{DOMAIN}", "password": "DemoAdmin#2026", "name": "Alex Admin"}
STAFF = [
    {"email": f"{role}@{DOMAIN}", "password": pw, "name": name, "role": role}
    for role, pw, name in [
        ("manager", "DemoManager#2026", "Morgan Manager"),
        ("kitchen", "DemoKitchen#2026", "Kai Kitchen"),
        ("server", "DemoServer#2026", "Sam Server"),
        ("cashier", "DemoCashier#2026", "Casey Cashier"),
    ]
]

SETTINGS_PATCH = {
    "currency": "USD",
    "timezone": "America/New_York",
    "locale": "en-US",
    "prices_include_tax": False,
    "tax_rates": [{"category": "standard", "name": "NYC sales tax", "percent": "8.875"}],
    "tip_options_percent": [10, 15, 20],
    "allow_custom_tip": True,
    "order_acceptance": "auto",
}

STATIONS = ["Grill", "Fryer", "Bar"]

GROUPS: dict[str, dict[str, Any]] = {
    "Doneness": {
        "min_select": 1,
        "max_select": 1,
        "options": [("Rare", 0), ("Medium rare", 0), ("Medium", 0), ("Well done", 0)],
    },
    "Add-ons": {
        "min_select": 0,
        "max_select": 3,
        "options": [("Smoked bacon", 250), ("Aged cheddar", 150), ("Avocado", 200), ("Fried egg", 150)],
    },
    "Dipping sauce": {
        "min_select": 0,
        "max_select": 2,
        "options": [("Garlic aioli", 0), ("Chipotle mayo", 0), ("Truffle ketchup", 100)],
    },
}

# name, description, price_minor, allergens, verified, dietary, stations, groups
MENU: dict[str, list[tuple[str, str, int, list[str], bool, list[str], list[str], list[str]]]] = {
    "Starters": [
        (
            "Crispy Calamari",
            "Lightly fried squid, lemon, garlic aioli.",
            1295,
            ["molluscs", "gluten", "eggs"],
            True,
            [],
            ["Fryer"],
            ["Dipping sauce"],
        ),
        (
            "Burrata & Heirloom Tomato",
            "Creamy burrata, basil oil, sourdough crumb.",
            1450,
            ["milk", "gluten"],
            True,
            ["vegetarian"],
            [],
            [],
        ),
        (
            "Truffle Fries",
            "Hand-cut fries, parmesan, truffle oil.",
            850,
            [],
            False,
            ["vegetarian"],
            ["Fryer"],
            ["Dipping sauce"],
        ),
        ("Soup of the Day", "Ask your server about today's soup.", 795, [], False, [], [], []),
    ],
    "Mains": [
        (
            "Bistro Burger",
            "Dry-aged beef, brioche bun, pickles, house sauce.",
            1895,
            ["gluten", "milk", "eggs", "sesame", "mustard"],
            True,
            [],
            ["Grill"],
            ["Doneness", "Add-ons"],
        ),
        (
            "Steak Frites",
            "10oz sirloin, herb butter, fries.",
            3200,
            ["milk"],
            True,
            ["gluten_free"],
            ["Grill", "Fryer"],
            ["Doneness"],
        ),
        (
            "Grilled Salmon",
            "Atlantic salmon, charred greens, lemon butter.",
            2650,
            ["fish", "milk"],
            True,
            ["gluten_free"],
            ["Grill"],
            [],
        ),
        (
            "Wild Mushroom Risotto",
            "Arborio rice, seasonal mushrooms, parmesan.",
            2200,
            ["milk", "celery"],
            True,
            ["vegetarian", "gluten_free"],
            [],
            [],
        ),
    ],
    "Desserts": [
        (
            "Chocolate Fondant",
            "Warm chocolate cake, vanilla ice cream.",
            1100,
            ["eggs", "milk", "gluten"],
            True,
            ["vegetarian"],
            [],
            [],
        ),
        (
            "Lemon Tart",
            "Shortcrust, lemon curd, crème fraîche.",
            950,
            ["gluten", "eggs", "milk"],
            True,
            ["vegetarian"],
            [],
            [],
        ),
    ],
    "Drinks": [
        (
            "House Lemonade",
            "Fresh lemons, mint, sparkling water.",
            495,
            [],
            True,
            ["vegan", "gluten_free"],
            ["Bar"],
            [],
        ),
        ("Craft IPA", "Local IPA, 16oz draught.", 800, ["gluten"], True, ["vegan"], ["Bar"], []),
        ("Espresso", "Double shot, house blend.", 375, [], True, ["vegan", "gluten_free"], ["Bar"], []),
    ],
}

TABLES = [("T1", 2), ("T2", 2), ("T3", 4), ("T4", 4), ("T5", 4), ("T6", 6), ("T7", 2), ("T8", 8)]


class Client:
    def __init__(self) -> None:
        self.http = httpx.Client(base_url=API, timeout=20.0)
        self.token: str | None = None
        self.location_id: str | None = None

    def call(self, method: str, path: str, expect: tuple[int, ...] = (200, 201, 204), **kw: Any) -> Any:
        headers = kw.pop("headers", {})
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        res = self.http.request(method, path, headers=headers, **kw)
        if res.status_code not in expect:
            raise SystemExit(f"{method} {path} -> {res.status_code}: {res.text[:500]}")
        return res.json() if res.content else None

    def loc(self, path: str) -> str:
        return f"/api/v1/locations/{self.location_id}{path}"

    def login(self, email: str, password: str) -> bool:
        res = self.http.post("/api/v1/auth/login", json={"email": email, "password": password})
        if res.status_code != 200:
            return False
        self.token = res.json()["access_token"]
        return True


def ensure_tenant(c: Client) -> bool:
    """Returns True when the tenant was created now."""
    if c.login(ADMIN["email"], ADMIN["password"]):
        return False
    if not BOOTSTRAP:
        raise SystemExit(
            "Set SMARTSERVE_BOOTSTRAP_TOKEN (same value as the API's) to onboard the demo tenant."
        )
    c.call(
        "POST",
        "/api/v1/onboarding",
        headers={"X-Bootstrap-Token": BOOTSTRAP},
        json={
            "tenant_name": TENANT,
            "location_name": LOCATION,
            "admin_email": ADMIN["email"],
            "admin_password": ADMIN["password"],
            "admin_name": ADMIN["name"],
            "currency": "USD",
            "timezone": "America/New_York",
        },
    )
    if not c.login(ADMIN["email"], ADMIN["password"]):
        raise SystemExit("Onboarded, but admin login failed")
    return True


def ensure_settings(c: Client) -> None:
    current = c.call("GET", c.loc("/settings"))
    merged = {**current["settings"], **SETTINGS_PATCH}
    if merged == current["settings"]:
        return
    c.call("PUT", c.loc("/settings"), json=merged, headers={"If-Match": str(current["version"])})
    print("  settings: USD, America/New_York, 8.875% tax, tips 10/15/20, auto acceptance")


def ensure_users(c: Client) -> None:
    existing = {u["email"] for u in c.call("GET", "/api/v1/users")}
    for s in STAFF:
        if s["email"] in existing:
            continue
        c.call(
            "POST",
            "/api/v1/users",
            json={
                "email": s["email"],
                "display_name": s["name"],
                "temporary_password": f"{s['password']}-setup",
                "memberships": [{"location_id": c.location_id, "roles": [s["role"]]}],
            },
        )
        _complete_first_login(s["email"], f"{s['password']}-setup", s["password"])
        print(f"  user: {s['email']} ({s['role']})")


def _complete_first_login(email: str, temporary: str, final: str) -> None:
    """The API refuses everything but a password change while a temporary password is in use.
    Demo accounts get their documented password set here so they can log straight in."""
    with httpx.Client(base_url=API, timeout=20.0) as http:
        res = http.post("/api/v1/auth/login", json={"email": email, "password": temporary})
        if res.status_code != 200:
            raise SystemExit(f"login {email} -> {res.status_code}: {res.text[:300]}")
        res = http.post(
            "/api/v1/auth/password",
            headers={"Authorization": f"Bearer {res.json()['access_token']}"},
            json={"current_password": temporary, "new_password": final},
        )
        if res.status_code != 200:
            raise SystemExit(f"password change {email} -> {res.status_code}: {res.text[:300]}")


def ensure_stations(c: Client) -> dict[str, str]:
    stations = {s["name"]: s["id"] for s in c.call("GET", c.loc("/kitchen/stations"))["stations"]}
    for i, name in enumerate(STATIONS, start=1):
        if name not in stations:
            stations[name] = c.call(
                "POST", c.loc("/kitchen/stations"), json={"name": name, "sort": i, "is_default": False}
            )["id"]
            print(f"  station: {name}")
    return stations


def ensure_menu(c: Client, stations: dict[str, str]) -> None:
    draft = c.call("GET", c.loc("/menu/draft"))
    groups = {g["name"]: g["id"] for g in draft["modifier_groups"]}
    for name, g in GROUPS.items():
        if name in groups:
            continue
        gid = c.call(
            "POST",
            c.loc("/menu/modifier-groups"),
            json={"name": name, "min_select": g["min_select"], "max_select": g["max_select"]},
        )["id"]
        for sort, (opt, delta) in enumerate(g["options"]):
            c.call(
                "POST",
                c.loc(f"/menu/modifier-groups/{gid}/options"),
                json={"name": opt, "price_delta_minor": delta, "sort": sort},
            )
        groups[name] = gid
        print(f"  modifier group: {name}")

    cats = {cat["name"]: cat for cat in draft["categories"]}
    created_any = False
    for sort, (cat_name, items) in enumerate(MENU.items()):
        if cat_name in cats:
            cat_id = cats[cat_name]["id"]
            have = {i["name"] for i in cats[cat_name]["items"]}
        else:
            cat_id = c.call(
                "POST", c.loc("/menu/categories"), json={"name": cat_name, "sort": sort, "is_active": True}
            )["id"]
            have = set()
            print(f"  category: {cat_name}")
        for isort, (name, desc, price, allergens, verified, dietary, st, grp) in enumerate(items):
            if name in have:
                continue
            item = c.call(
                "POST",
                c.loc("/menu/items"),
                json={
                    "category_id": cat_id,
                    "name": name,
                    "description": desc,
                    "price_minor": price,
                    "tax_category": "standard",
                    "allergens": allergens,
                    "allergen_info_verified": verified,
                    "dietary_labels": dietary,
                    "station_ids": [stations[s] for s in st],
                    "sort": isort,
                    "is_active": True,
                },
            )
            if grp:
                c.call(
                    "PUT",
                    c.loc(f"/menu/items/{item['id']}/modifier-groups"),
                    json={"group_ids": [groups[g] for g in grp]},
                )
            created_any = True
    if created_any or draft["current_version_number"] is None:
        v = c.call("POST", c.loc("/menu/publish"))
        print(f"  menu published: version {v['number']} ({v['item_count']} items)")


def ensure_tables(c: Client) -> list[dict[str, Any]]:
    existing = {t["label"] for t in c.call("GET", c.loc("/tables"))}
    for label, cap in TABLES:
        if label not in existing:
            c.call("POST", c.loc("/tables"), json={"label": label, "capacity": cap})
    tables = c.call("GET", c.loc("/tables"))
    return sorted(tables, key=lambda t: (len(t["label"]), t["label"]))


def main() -> None:
    c = Client()
    try:
        c.http.get("/api/health/live").raise_for_status()
    except httpx.HTTPError as exc:
        raise SystemExit(f"API not reachable at {API}: {exc}") from exc

    created = ensure_tenant(c)
    print(("Created" if created else "Found existing") + f" tenant '{TENANT}'.")
    locs = c.call("GET", "/api/v1/locations")
    c.location_id = locs[0]["id"]
    ensure_settings(c)
    ensure_users(c)
    stations = ensure_stations(c)
    ensure_menu(c, stations)
    tables = ensure_tables(c)

    print("\nStaff logins (synthetic demo credentials):")
    print(f"  {'admin':8} {ADMIN['email']:32} {ADMIN['password']}")
    for s in STAFF:
        print(f"  {s['role']:8} {s['email']:32} {s['password']}")
    print("\nCustomer table URLs (QR codes):")
    for t in tables:
        qr = c.call("GET", c.loc(f"/tables/{t['id']}/qr"))
        print(f"  {t['label']:4} [{t['status']}] {qr['url']}")
    print(f"\nLocation id: {c.location_id}")


if __name__ == "__main__":
    main()
