"""Add the edge-case data the UI test plan needs (docs/testing/UI_TEST_PLAN.md).

Run after scripts/seed_demo.py (and optionally scripts/seed_live_service.py). Everything
goes through the public HTTP API. Safe to re-run: existing records are found and reused.

What it adds:
  Demo Bistro — Main Street (the main location)
    * Table T9 out of service ("Wobbly leg"), table T10 whose QR code was rotated (the
      old link is printed so you can check that it no longer works), and a table with
      the longest allowed label.
    * Category "QA Test Items": a $0.00 item, a $350.00 item, a very long name, a name
      containing HTML, an item with no description, an item with unverified allergens and
      an item with a required pick-exactly-two option group.
    * Category "Brunch (hidden)" switched off, so guests must never see it.
  Demo Bistro — Riverside (a second location, configured the opposite way)
    * Prices include tax, 12.5% service charge, no tips, no bill splitting, orders need
      kitchen acceptance, each phone gets its own table session, no guest cancellation.
    * Its own station, three-item menu and tables R1, R2.
  Users
    * multi@    manager at BOTH locations (location switcher)
    * riverside@ server at Riverside only (must not see Main Street)
    * newhire@  server with a temporary password (forced change at first sign-in)
    * former@   deactivated server (sign-in must fail)
  A second restaurant company, "Harbor Cafe", with its own admin, menu and table H1,
  for checking that one restaurant can never see another's data.

Usage:
    SMARTSERVE_API_URL=http://127.0.0.1:8100 SMARTSERVE_BOOTSTRAP_TOKEN=dev-bootstrap-token \
        uv run python scripts/seed_edge_cases.py

All data is synthetic; passwords are for local development only.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

API = os.environ.get("SMARTSERVE_API_URL", "http://127.0.0.1:8000").rstrip("/")
BOOTSTRAP = os.environ.get("SMARTSERVE_BOOTSTRAP_TOKEN", "")
DOMAIN = "demo-bistro.example"
ADMIN = (f"admin@{DOMAIN}", "DemoAdmin#2026")
RIVERSIDE = "Demo Bistro — Riverside"
LONG_LABEL = "Patio 12 - window seat by the fountain"  # 38 chars, label limit is 40
HARBOR_ADMIN = ("admin@harbor-cafe.example", "HarborAdmin#2026")

RIVERSIDE_SETTINGS = {
    "currency": "USD",
    "timezone": "America/Los_Angeles",
    "locale": "en-US",
    "prices_include_tax": True,
    "tax_rates": [{"category": "standard", "name": "CA sales tax", "percent": "9.5"}],
    "service_charge_percent": "12.5",
    "service_charge_taxable": False,
    "tip_options_percent": [],
    "allow_custom_tip": False,
    "order_acceptance": "manual",
    "split_bill_policy": "disabled",
    "shared_table_sessions": False,
    "customer_cancel_window_seconds": 0,
}


class Api:
    def __init__(self) -> None:
        self.http = httpx.Client(base_url=API, timeout=20.0)

    def call(self, method: str, path: str, ok: tuple[int, ...] = (200, 201, 204), **kw: Any) -> Any:
        res = self.http.request(method, path, **kw)
        if res.status_code not in ok:
            raise SystemExit(f"{method} {path} -> {res.status_code}: {res.text[:400]}")
        return res.json() if res.content else None

    def login(self, email: str, password: str) -> bool:
        res = self.http.post("/api/v1/auth/login", json={"email": email, "password": password})
        if res.status_code != 200:
            return False
        self.http.headers["Authorization"] = f"Bearer {res.json()['access_token']}"
        return True


def L(loc: str, path: str) -> str:
    return f"/api/v1/locations/{loc}{path}"


def put_settings(a: Api, loc: str, patch: dict[str, Any]) -> None:
    cur = a.call("GET", L(loc, "/settings"))
    merged = {**cur["settings"], **patch}
    if merged != cur["settings"]:
        a.call("PUT", L(loc, "/settings"), json=merged, headers={"If-Match": str(cur["version"])})


def ensure_table(a: Api, loc: str, label: str, capacity: int = 4) -> dict[str, Any]:
    for t in a.call("GET", L(loc, "/tables")):
        if t["label"] == label:
            return t
    return a.call("POST", L(loc, "/tables"), json={"label": label, "capacity": capacity})


def ensure_category(a: Api, loc: str, name: str, sort: int, active: bool = True) -> tuple[str, set[str]]:
    draft = a.call("GET", L(loc, "/menu/draft"))
    for c in draft["categories"]:
        if c["name"] == name:
            return c["id"], {i["name"] for i in c["items"]}
    cat = a.call("POST", L(loc, "/menu/categories"), json={"name": name, "sort": sort, "is_active": active})
    return cat["id"], set()


def item(cat: str, name: str, price: int, **extra: Any) -> dict[str, Any]:
    return {
        "category_id": cat,
        "name": name,
        "description": extra.pop("description", ""),
        "price_minor": price,
        "tax_category": "standard",
        "allergens": extra.pop("allergens", []),
        "allergen_info_verified": extra.pop("verified", False),
        "dietary_labels": extra.pop("dietary", []),
        "station_ids": extra.pop("stations", []),
        "sort": extra.pop("sort", 0),
        "is_active": True,
    }


def ensure_user(
    a: Api, email: str, name: str, password: str, memberships: list[dict[str, Any]], finish_setup: bool = True
) -> dict[str, Any]:
    for u in a.call("GET", "/api/v1/users"):
        if u["email"] == email:
            return u
    temp = f"{password}-setup" if finish_setup else password
    u = a.call(
        "POST",
        "/api/v1/users",
        json={
            "email": email,
            "display_name": name,
            "temporary_password": temp,
            "memberships": memberships,
        },
    )
    if finish_setup:
        with httpx.Client(base_url=API, timeout=20.0) as h:
            tok = h.post("/api/v1/auth/login", json={"email": email, "password": temp}).json()["access_token"]
            r = h.post(
                "/api/v1/auth/password",
                headers={"Authorization": f"Bearer {tok}"},
                json={"current_password": temp, "new_password": password},
            )
            if r.status_code != 200:
                raise SystemExit(f"password change {email} -> {r.status_code}: {r.text[:300]}")
    return u


def main_street(a: Api, main: str) -> dict[str, str]:
    urls: dict[str, str] = {}
    # Tables -----------------------------------------------------------------
    t9 = ensure_table(a, main, "T9", 2)
    if t9["status"] != "OUT_OF_SERVICE":
        a.call(
            "POST",
            L(main, f"/tables/{t9['id']}/out-of-service"),
            json={"reason": "Wobbly leg, waiting for repair"},
        )
    t10 = ensure_table(a, main, "T10", 4)
    if t10.get("qr_rotated_at") is None:
        urls["T10 old (must fail)"] = a.call("GET", L(main, f"/tables/{t10['id']}/qr"))["url"]
        a.call("POST", L(main, f"/tables/{t10['id']}/qr/rotate"))
    urls["T10 current"] = a.call("GET", L(main, f"/tables/{t10['id']}/qr"))["url"]
    longt = ensure_table(a, main, LONG_LABEL, 6)
    urls[LONG_LABEL] = a.call("GET", L(main, f"/tables/{longt['id']}/qr"))["url"]

    # Menu -------------------------------------------------------------------
    stations = {s["name"]: s["id"] for s in a.call("GET", L(main, "/kitchen/stations"))["stations"]}
    draft = a.call("GET", L(main, "/menu/draft"))
    groups = {g["name"]: g["id"] for g in draft["modifier_groups"]}
    if "Choose two sides" not in groups:
        gid = a.call(
            "POST",
            L(main, "/menu/modifier-groups"),
            json={"name": "Choose two sides", "min_select": 2, "max_select": 2},
        )["id"]
        for i, (n, d) in enumerate([("Fries", 0), ("Side salad", 0), ("Mash", 0), ("Grilled veg", 150)]):
            a.call(
                "POST",
                L(main, f"/menu/modifier-groups/{gid}/options"),
                json={"name": n, "price_delta_minor": d, "sort": i},
            )
        groups["Choose two sides"] = gid

    changed = False
    cat, have = ensure_category(a, main, "QA Test Items", 90)
    specs = [
        item(cat, "Tap Water", 0, description="Free still tap water.", verified=True, dietary=["vegan"]),
        item(
            cat,
            "Wagyu Tasting Menu for Two",
            35000,
            description="Seven courses. Price is for two guests.",
            allergens=["milk", "gluten", "fish"],
            verified=True,
            stations=[stations["Grill"]],
        ),
        item(
            cat,
            "Slow-braised heritage pork shoulder with caramelised apple, celeriac purée, "
            "crackling and a deliberately very long name",
            2450,
            description="Tests wrapping of long names on every screen. " * 8,
            allergens=["celery", "milk"],
            verified=True,
            stations=[stations["Grill"]],
        ),
        item(
            cat,
            "<b>Bold</b> <img src=x onerror=alert(1)> Special",
            900,
            description="If you see a pop-up or bold text, the page is unsafe. <script>alert(2)</script>",
            verified=False,
        ),
        item(cat, "Mystery Bread", 400, description="", verified=False),
        item(
            cat,
            "Market Fish Plate",
            2800,
            description="Fish of the day with two sides.",
            allergens=["fish"],
            verified=True,
            stations=[stations["Grill"]],
        ),
    ]
    for spec in specs:
        if spec["name"] in have:
            continue
        created = a.call("POST", L(main, "/menu/items"), json=spec)
        if spec["name"] == "Market Fish Plate":
            a.call(
                "PUT",
                L(main, f"/menu/items/{created['id']}/modifier-groups"),
                json={"group_ids": [groups["Choose two sides"]]},
            )
        changed = True
    hidden, have_hidden = ensure_category(a, main, "Brunch (hidden)", 95, active=False)
    if "Eggs Benedict" not in have_hidden:
        a.call(
            "POST",
            L(main, "/menu/items"),
            json=item(hidden, "Eggs Benedict", 1500, allergens=["eggs", "gluten", "milk"], verified=True),
        )
        changed = True
    if changed:
        a.call("POST", L(main, "/menu/publish"))
    return urls


def riverside(a: Api) -> tuple[str, dict[str, str]]:
    locs = {loc["name"]: loc["id"] for loc in a.call("GET", "/api/v1/locations")}
    loc = locs.get(RIVERSIDE) or a.call("POST", "/api/v1/locations", json={"name": RIVERSIDE})["id"]
    put_settings(a, loc, RIVERSIDE_SETTINGS)
    stations = {s["name"]: s["id"] for s in a.call("GET", L(loc, "/kitchen/stations"))["stations"]}
    if "Line" not in stations:
        stations["Line"] = a.call(
            "POST", L(loc, "/kitchen/stations"), json={"name": "Line", "sort": 1, "is_default": True}
        )["id"]
    cat, have = ensure_category(a, loc, "Riverside Plates", 0)
    created = False
    for name, price in [("Fish Tacos", 1600), ("Caesar Salad", 1300), ("Iced Tea", 450)]:
        if name not in have:
            a.call(
                "POST",
                L(loc, "/menu/items"),
                json=item(cat, name, price, verified=True, stations=[stations["Line"]]),
            )
            created = True
    if created:
        a.call("POST", L(loc, "/menu/publish"))
    urls = {}
    for label in ("R1", "R2"):
        t = ensure_table(a, loc, label)
        urls[f"Riverside {label}"] = a.call("GET", L(loc, f"/tables/{t['id']}/qr"))["url"]
    return loc, urls


def harbor() -> dict[str, str]:
    h = Api()
    if not h.login(*HARBOR_ADMIN):
        if not BOOTSTRAP:
            raise SystemExit("Set SMARTSERVE_BOOTSTRAP_TOKEN to create the second restaurant (Harbor Cafe).")
        h.call(
            "POST",
            "/api/v1/onboarding",
            headers={"X-Bootstrap-Token": BOOTSTRAP},
            json={
                "tenant_name": "Harbor Cafe",
                "location_name": "Harbor Cafe — Pier 3",
                "admin_email": HARBOR_ADMIN[0],
                "admin_password": HARBOR_ADMIN[1],
                "admin_name": "Harper Harbor",
                "currency": "USD",
                "timezone": "America/Chicago",
            },
        )
        h.login(*HARBOR_ADMIN)
    loc = h.call("GET", "/api/v1/locations")[0]["id"]
    cat, have = ensure_category(h, loc, "Harbor Menu", 0)
    if "Clam Chowder" not in have:
        h.call(
            "POST",
            L(loc, "/menu/items"),
            json=item(cat, "Clam Chowder", 1100, allergens=["molluscs", "milk"], verified=True),
        )
        h.call("POST", L(loc, "/menu/publish"))
    t = ensure_table(h, loc, "H1")
    return {"Harbor Cafe H1": h.call("GET", L(loc, f"/tables/{t['id']}/qr"))["url"]}


def main() -> None:
    a = Api()
    if not a.login(*ADMIN):
        raise SystemExit("Demo admin login failed: run scripts/seed_demo.py first.")
    locs = {loc["name"]: loc["id"] for loc in a.call("GET", "/api/v1/locations")}
    main_loc = next(v for k, v in locs.items() if k != RIVERSIDE)

    urls = main_street(a, main_loc)
    print("Main Street: T9 out of service, T10 QR rotated, long-label table, QA Test Items, hidden Brunch")
    river, river_urls = riverside(a)
    urls.update(river_urls)
    print(
        "Riverside: tax-inclusive, 12.5% service charge, no tips/splits, manual acceptance, private sessions"
    )

    ensure_user(
        a,
        f"multi@{DOMAIN}",
        "Mika Multi",
        "DemoMulti#2026",
        [{"location_id": main_loc, "roles": ["manager"]}, {"location_id": river, "roles": ["manager"]}],
    )
    ensure_user(
        a,
        f"riverside@{DOMAIN}",
        "Rory Riverside",
        "DemoRiver#2026",
        [{"location_id": river, "roles": ["server"]}],
    )
    ensure_user(
        a,
        f"newhire@{DOMAIN}",
        "Nico Newhire",
        "Welcome#2026-temp",
        [{"location_id": main_loc, "roles": ["server"]}],
        finish_setup=False,
    )
    former = ensure_user(
        a,
        f"former@{DOMAIN}",
        "Fran Former",
        "DemoFormer#2026",
        [{"location_id": main_loc, "roles": ["server"]}],
    )
    if former["status"] != "deactivated":
        a.call("PATCH", f"/api/v1/users/{former['id']}", json={"status": "deactivated"})
    print("Users: multi@, riverside@, newhire@ (temporary password), former@ (deactivated)")

    urls.update(harbor())
    print("Second restaurant: Harbor Cafe")

    print("\nExtra logins (synthetic):")
    for role, email, pw in [
        ("manager, both locations", f"multi@{DOMAIN}", "DemoMulti#2026"),
        ("server, Riverside only", f"riverside@{DOMAIN}", "DemoRiver#2026"),
        ("server, temp password", f"newhire@{DOMAIN}", "Welcome#2026-temp"),
        ("deactivated server", f"former@{DOMAIN}", "DemoFormer#2026"),
        ("Harbor Cafe admin", HARBOR_ADMIN[0], HARBOR_ADMIN[1]),
    ]:
        print(f"  {role:26} {email:32} {pw}")
    print("\nExtra table links:")
    for k, v in urls.items():
        print(f"  {k:40} {v}")


if __name__ == "__main__":
    main()
