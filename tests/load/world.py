"""Builds the load-test world through the public API: one tenant, N locations, each with the
demo menu (reused from scripts/seed_demo.py), kitchen stations and T tables with QR tokens.

All data is synthetic (.example domain, generated names).
"""

from __future__ import annotations

import asyncio
import random
import uuid
from dataclasses import dataclass, field
from typing import Any

from scripts.seed_demo import GROUPS, MENU, SETTINGS_PATCH, STATIONS
from tests.load.client import Api, Staff

ADMIN_PASSWORD = "LoadAdmin#2026-synthetic"  # synthetic, local load DB only


@dataclass
class Table:
    id: str
    label: str
    qr_token: str


@dataclass
class Location:
    id: str
    name: str
    staff: Staff
    tables: list[Table] = field(default_factory=list)
    menu: dict[str, Any] = field(default_factory=dict)


@dataclass
class World:
    tenant_id: str
    admin_email: str
    locations: list[Location]

    @property
    def tables(self) -> list[tuple[Location, Table]]:
        return [(loc, t) for loc in self.locations for t in loc.tables]


async def login(api: Api, email: str, password: str) -> str:
    r = await api.call(
        "POST",
        "/api/v1/auth/login",
        "POST /auth/login",
        json={"email": email, "password": password},
        headers={"X-Forwarded-For": f"10.255.{random.randint(0, 255)}.{random.randint(1, 254)}"},
    )
    assert r is not None
    return str(r.json()["access_token"])


async def build_world(api: Api, bootstrap: str, n_locations: int, n_tables: int, run_id: str) -> World:
    email = f"admin+{run_id}@load-test.example"
    r = await api.call(
        "POST",
        "/api/v1/onboarding",
        "POST /onboarding",
        json={
            "tenant_name": f"Load Tenant {run_id}",
            "location_name": "Load Location 1",
            "admin_email": email,
            "admin_password": ADMIN_PASSWORD,
            "admin_name": "Load Admin",
            "currency": "USD",
            "timezone": "America/New_York",
        },
        headers={"X-Bootstrap-Token": bootstrap},
    )
    assert r is not None
    onboarded = r.json()
    token = await login(api, email, ADMIN_PASSWORD)
    loc_ids = [str(onboarded["location_id"])]
    admin = Staff(api, token, loc_ids[0])
    for i in range(2, n_locations + 1):
        r = await api.call(
            "POST",
            "/api/v1/locations",
            "POST /locations",
            json={"name": f"Load Location {i}"},
            headers=admin.h,
        )
        assert r is not None
        loc_ids.append(str(r.json()["id"]))
    locations = await asyncio.gather(
        *[
            _build_location(api, token, lid, f"Load Location {i + 1}", n_tables)
            for i, lid in enumerate(loc_ids)
        ]
    )
    return World(str(onboarded["tenant_id"]), email, list(locations))


async def _build_location(api: Api, token: str, location_id: str, name: str, n_tables: int) -> Location:
    s = Staff(api, token, location_id)
    current = await s.req("GET", "/settings", "GET /settings")
    merged = {**current["settings"], **SETTINGS_PATCH}
    await s.api.call(
        "PUT",
        s.loc("/settings"),
        "PUT /settings",
        json=merged,
        headers={**s.h, "If-Match": str(current["version"])},
    )
    stations = {}
    for i, st in enumerate(STATIONS, start=1):
        stations[st] = (
            await s.req("POST", "/kitchen/stations", "POST /kitchen/stations", {"name": st, "sort": i})
        )["id"]
    groups = {}
    for gname, g in GROUPS.items():
        gid = (
            await s.req(
                "POST",
                "/menu/modifier-groups",
                "POST /menu/modifier-groups",
                {"name": gname, "min_select": g["min_select"], "max_select": g["max_select"]},
            )
        )["id"]
        for sort, (opt, delta) in enumerate(g["options"]):
            await s.req(
                "POST",
                f"/menu/modifier-groups/{gid}/options",
                "POST /menu/modifier-groups/{id}/options",
                {"name": opt, "price_delta_minor": delta, "sort": sort},
            )
        groups[gname] = gid
    for sort, (cat_name, items) in enumerate(MENU.items()):
        cat_id = (
            await s.req("POST", "/menu/categories", "POST /menu/categories", {"name": cat_name, "sort": sort})
        )["id"]
        for isort, (iname, desc, price, allergens, verified, dietary, st, grp) in enumerate(items):
            item = await s.req(
                "POST",
                "/menu/items",
                "POST /menu/items",
                {
                    "category_id": cat_id,
                    "name": iname,
                    "description": desc,
                    "price_minor": price,
                    "tax_category": "standard",
                    "allergens": allergens,
                    "allergen_info_verified": verified,
                    "dietary_labels": dietary,
                    "station_ids": [stations[x] for x in st],
                    "sort": isort,
                },
            )
            if grp:
                await s.req(
                    "PUT",
                    f"/menu/items/{item['id']}/modifier-groups",
                    "PUT /menu/items/{id}/modifier-groups",
                    {"group_ids": [groups[x] for x in grp]},
                )
    await s.req("POST", "/menu/publish", "POST /menu/publish")
    loc = Location(location_id, name, s)
    for i in range(1, n_tables + 1):
        t = await s.req("POST", "/tables", "POST /tables", {"label": f"T{i}", "capacity": 4})
        qr = await s.req("GET", f"/tables/{t['id']}/qr", "GET /tables/{id}/qr")
        loc.tables.append(Table(t["id"], t["label"], qr["url"].rsplit("/t/", 1)[1]))
    return loc


def random_cart(menu: dict[str, Any], rng: random.Random, max_lines: int = 3) -> list[dict[str, Any]]:
    """A valid cart from the customer menu: required modifier groups get min_select options."""
    items = [i for c in menu["categories"] for i in c["items"] if i["is_available"]]
    lines = []
    for item in rng.sample(items, k=min(len(items), rng.randint(1, max_lines))):
        opts: list[str] = []
        for g in item["modifier_groups"]:
            avail = [o["id"] for o in g["options"] if o["is_available"]]
            n = g["min_select"] + (1 if g["max_select"] > g["min_select"] and rng.random() < 0.3 else 0)
            opts += rng.sample(avail, k=min(n, len(avail), g["max_select"]))
        line: dict[str, Any] = {"menu_item_id": item["id"], "quantity": rng.randint(1, 2)}
        if opts:
            line["modifier_option_ids"] = opts
        if rng.random() < 0.15:
            line["special_instructions"] = rng.choice(["no onions", "extra crispy", "sauce on the side"])
        lines.append(line)
    return lines


def new_ip(rng: random.Random) -> str:
    return f"10.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"


def run_id() -> str:
    return uuid.uuid4().hex[:8]
