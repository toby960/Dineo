"""Menu domain rules (pure: no database, no framework).

Allergen and dietary data are explicit, enumerated facts maintained by staff. Nothing in
this module (or any AI feature) may infer them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from shared_kernel.errors import ValidationFailed

# EU FIC 14 major allergens (superset of the US "big 9").
ALLERGEN_CODES: frozenset[str] = frozenset(
    {
        "celery",
        "crustaceans",
        "eggs",
        "fish",
        "gluten",
        "lupin",
        "milk",
        "molluscs",
        "mustard",
        "peanuts",
        "sesame",
        "soybeans",
        "sulphites",
        "tree_nuts",
    }
)

DIETARY_LABELS: frozenset[str] = frozenset(
    {"vegetarian", "vegan", "halal", "kosher", "gluten_free", "dairy_free", "nut_free", "spicy"}
)

MAX_PRICE_MINOR = 10_000_000  # 100,000.00 in a 2-decimal currency; guards fat-finger input
MAX_GROUP_SELECT = 50

UNVERIFIED_ALLERGEN_NOTICE = "Allergen information has not been verified. Please ask staff before ordering."


def normalize_codes(values: Iterable[str], allowed: frozenset[str], field: str) -> list[str]:
    """Deduplicate, sort, and reject unknown codes (never guess)."""
    out = sorted({v.strip().lower() for v in values})
    unknown = [v for v in out if v not in allowed]
    if unknown:
        raise ValidationFailed(
            f"Unknown {field}: {', '.join(unknown)}",
            code="INVALID_CODES",
            details=[{"field": field, "unknown": unknown, "allowed": sorted(allowed)}],
        )
    return out


def validate_price(price_minor: int, field: str = "price_minor") -> int:
    if price_minor < 0 or price_minor > MAX_PRICE_MINOR:
        raise ValidationFailed(
            f"{field} must be between 0 and {MAX_PRICE_MINOR}",
            code="INVALID_PRICE",
            details=[{"field": field}],
        )
    return price_minor


def validate_group_bounds(min_select: int, max_select: int) -> None:
    """Invariant: 0 <= min_select <= max_select, 1 <= max_select <= MAX_GROUP_SELECT."""
    if min_select < 0:
        raise ValidationFailed("min_select must be >= 0", code="INVALID_MODIFIER_GROUP")
    if max_select < 1 or max_select > MAX_GROUP_SELECT:
        raise ValidationFailed(
            f"max_select must be between 1 and {MAX_GROUP_SELECT}", code="INVALID_MODIFIER_GROUP"
        )
    if min_select > max_select:
        raise ValidationFailed("min_select must be <= max_select", code="INVALID_MODIFIER_GROUP")


@dataclass(frozen=True)
class GroupShape:
    """What publication needs to know about a modifier group."""

    id: str
    name: str
    min_select: int
    max_select: int
    option_count: int


def group_publication_problems(group: GroupShape) -> list[dict[str, object]]:
    """A group attached to a published item must be satisfiable by a customer."""
    problems: list[dict[str, object]] = []
    if group.option_count == 0:
        problems.append({"modifier_group_id": group.id, "problem": "group has no options"})
    elif group.option_count < group.min_select:
        problems.append(
            {
                "modifier_group_id": group.id,
                "problem": f"min_select={group.min_select} but only {group.option_count} options",
            }
        )
    return problems


def effectively_available(item_available: bool, groups: Iterable[tuple[int, Iterable[bool]]]) -> bool:
    """An item can be ordered only if it is not 86'd AND every modifier group can still be
    satisfied: at least `min_select` of its options are available.

    `groups` is (min_select, option availabilities) per attached group. Without this, an item
    whose required options are all 86'd looks orderable but every order for it is rejected.
    """
    return item_available and all(sum(1 for ok in opts if ok) >= min_select for min_select, opts in groups)
