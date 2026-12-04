# menu

Owner: Agent B. Spec: `docs/architecture/MODULE_CATALOG.md#menu`, CLAUDE.md §7.3.

## Purpose
Staff maintain a **draft** menu (categories, items, modifier groups/options). Publishing
creates an immutable **MenuVersion** snapshot that customers browse and ordering validates
against. A separate **live availability overlay** (86'ing) applies immediately without
republishing.

Non-goals (R1): menu schedules / dayparts, images upload (only an https URL), per-item
inventory, translations, AI-generated descriptions. Allergen data is never inferred.

## Entities & invariants
| Table | Notes |
|---|---|
| `menu_categories` | name, sort, is_active |
| `menu_items` | category (same location), name, description, `price_minor` (0..10,000,000), `tax_category` (`^[a-z0-9_]{1,40}$`, default `standard`; billing falls back to standard for unknown), `image_url` (https only), `allergens` (enumerated EU-14 codes), `allergen_info_verified`, `dietary_labels` (enumerated), `station_ids` (opaque UUIDs for kitchen routing), sort, is_active |
| `menu_modifier_groups` | `0 <= min_select <= max_select`, `1 <= max_select <= 50` |
| `menu_modifier_options` | `price_delta_minor >= 0` (no negative modifiers in R1), sort |
| `menu_item_modifier_groups` | ordered item↔group attachment, unique pair |
| `menu_versions` | insert-only; `number` increments per location; `snapshot` JSONB (currency + full tree); `published_by`, `published_at` |
| `menu_availability` | overlay rows `(location, target_kind item|option, target_id) -> is_available`; absent row = available |

* Unknown allergen/dietary codes are rejected (422 `INVALID_CODES`), never guessed.
* Names are unique, case-insensitively, within their parent: categories per location, items
  per category (also checked when an item moves category), options per modifier group
  (409 `DUPLICATE_NAME`). Modifier groups may share a name ("Size" for drinks and pizzas).
  App-level check only (no DB constraint): a simultaneous duplicate by two editors is possible.
* Prices are strict JSON integers (`true`, `"100"`, `1.5` are 422).
* `image_url`: `https://` + hostname (no user-info) + optional port + RFC 3986 characters only;
  quotes, `<`, `>`, backslash and whitespace are rejected so the value is attribute-safe.
* Text inputs containing NUL characters are 422 (PostgreSQL cannot store them).
* Customers see `allergen_notice` ("ask staff") for items with `allergen_info_verified=false`.
* Publication only includes active items in active categories and is refused
  (422 `MENU_NOT_PUBLISHABLE`, details per problem) if the menu is empty or an attached
  group has no options / fewer options than `min_select`.
* The snapshot stores the location currency at publish time; prices in a version never change.
* Concurrent publishes are serialized with a transaction-scoped advisory lock.
* Availability can be set for anything in the draft **or** in the current published
  version (so a draft deletion never prevents 86'ing a sellable item).

## API (`/api/v1/locations/{location_id}/menu`)
Reads need `menu.read`; writes need `menu.manage`.
`GET|POST /categories`, `PATCH|DELETE /categories/{id}` (409 `CATEGORY_NOT_EMPTY`),
`GET|POST /items` (`?category_id=`), `GET|PATCH|DELETE /items/{id}`,
`PUT /items/{id}/modifier-groups {group_ids}` (ordered, replaces),
`GET|POST /modifier-groups`, `GET|PATCH|DELETE /modifier-groups/{id}`,
`POST /modifier-groups/{id}/options`, `PATCH|DELETE /modifier-options/{id}`,
`PATCH /items/{id}/availability` and `PATCH /modifier-options/{id}/availability`
(`menu.manage` **or** `kitchen.operate`), `GET /draft`, `POST /publish`,
`GET /versions`, `GET /versions/{id}` (includes snapshot).

Customer: `GET /api/v1/customer/menu` (table session via `tables.public.require_table_session`)
— current published version with live availability; unavailable items/options are
flagged (`is_available=false`), not hidden. An item is also flagged unavailable when one of
its modifier groups has fewer available options than `min_select` (it could not be ordered). 404 `MENU_NOT_PUBLISHED` when nothing published.

Audit: `menu.published`, `menu.item_price_changed` (draft), `menu.availability_changed`.

## Public interface (`public.py`)
`get_orderable_items(session, tenant_id, location_id, item_ids) -> MenuSnapshot` — resolves
against the currently published version; missing ids are absent; `is_available` reflects
the overlay at call time (effective: false when a modifier group can no longer be satisfied);
raises `NotFound(code="MENU_NOT_PUBLISHED")`. Parsed snapshots
are cached in-process by version id (safe: versions are immutable).

## Events
None emitted or consumed in R1.

## Dependencies
`identity.public` (staff auth), `restaurants.public.get_location_settings` (currency),
`tables.public.require_table_session` (customer route).

## Tests
`modules/menu/tests/unit` (group bounds, prices, allergen codes, publish rules, snapshot
immutability) and `modules/menu/tests/api` (auth/403/404 wrong tenant/422/404 missing,
CRUD, draft-vs-published isolation, version immutability, availability overlay,
`get_orderable_items`), `tests/api/test_menu_qa.py` (price/bounds/URL/NUL validation,
duplicate names, effective availability, publish/version immutability, customer read-model
scoping, allergen facts) and `tests/api/test_route_sweep.py` (every route: anonymous, wrong
tenant, malformed bodies; never 5xx).

## Known limitations
* Menu schedules (time-of-day availability) are not implemented; `get_orderable_items`
  reflects only the 86 overlay.
* No pagination on list endpoints (menus are small); no optimistic concurrency on draft edits.
* Draft deletes are hard deletes (history lives in published versions).
* Availability is per location and not versioned (audit log records changes).
