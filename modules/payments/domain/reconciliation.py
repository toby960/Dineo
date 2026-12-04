"""Pure reconciliation: provider records vs internal payments for one business day."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from modules.payments.domain.model import COLLECTED_STATUSES, PaymentStatus


@dataclass(frozen=True)
class ProviderRecord:
    provider_reference: str
    status: str  # open / approved / declined / expired
    charged_minor: int
    currency: str
    refunded_minor: int


@dataclass(frozen=True)
class InternalRecord:
    payment_id: uuid.UUID
    provider_reference: str | None
    status: PaymentStatus
    charged_minor: int  # amount + tip
    currency: str
    refunded_minor: int


@dataclass(frozen=True)
class Mismatch:
    kind: str
    provider_reference: str | None
    payment_id: uuid.UUID | None
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "provider_reference": self.provider_reference,
            "payment_id": str(self.payment_id) if self.payment_id else None,
            "detail": self.detail,
        }


def reconcile(provider: list[ProviderRecord], internal: list[InternalRecord]) -> list[Mismatch]:
    out: list[Mismatch] = []
    by_ref = {p.provider_reference: p for p in provider}
    seen: set[str] = set()
    for rec in internal:
        if rec.status == PaymentStatus.EXCEPTION:
            out.append(
                Mismatch("UNRESOLVED_EXCEPTION", rec.provider_reference, rec.payment_id, "needs review")
            )
        if rec.provider_reference is None:
            continue  # failed before reaching the provider
        seen.add(rec.provider_reference)
        p = by_ref.get(rec.provider_reference)
        collected = rec.status in COLLECTED_STATUSES
        if p is None:
            out.append(
                Mismatch(
                    "MISSING_AT_PROVIDER", rec.provider_reference, rec.payment_id, f"internal {rec.status}"
                )
            )
            continue
        approved = p.status == "approved"
        if approved and not collected and rec.status != PaymentStatus.EXCEPTION:
            out.append(
                Mismatch(
                    "STATUS_MISMATCH",
                    p.provider_reference,
                    rec.payment_id,
                    f"provider approved, internal {rec.status}",
                )
            )
        elif collected and not approved:
            out.append(
                Mismatch(
                    "STATUS_MISMATCH",
                    p.provider_reference,
                    rec.payment_id,
                    f"provider {p.status}, internal {rec.status}",
                )
            )
        elif rec.status == PaymentStatus.PENDING and p.status == "expired":
            out.append(Mismatch("STALE_PENDING", p.provider_reference, rec.payment_id, "checkout expired"))
        if approved and collected:
            if p.charged_minor != rec.charged_minor or p.currency != rec.currency:
                out.append(
                    Mismatch(
                        "AMOUNT_MISMATCH",
                        p.provider_reference,
                        rec.payment_id,
                        f"provider {p.charged_minor} {p.currency}, "
                        f"internal {rec.charged_minor} {rec.currency}",
                    )
                )
            if p.refunded_minor != rec.refunded_minor:
                out.append(
                    Mismatch(
                        "REFUND_MISMATCH",
                        p.provider_reference,
                        rec.payment_id,
                        f"provider refunded {p.refunded_minor}, internal {rec.refunded_minor}",
                    )
                )
    for p in provider:
        if p.provider_reference not in seen and p.status == "approved":
            out.append(
                Mismatch(
                    "MISSING_INTERNALLY",
                    p.provider_reference,
                    None,
                    f"provider approved {p.charged_minor} {p.currency} with no internal payment",
                )
            )
    return out
