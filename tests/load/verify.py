"""Read-only correctness checks against the load database after (or between) scenarios.

These are invariants, so they hold regardless of how much load ran: every accepted order has
kitchen tickets, each bill is settled at most once with exactly the money that arrived, no
payment emitted payment.succeeded twice, no dead letters, the outbox drained, and the payments
report agrees with the ledger.
"""

from __future__ import annotations

import time
from typing import Any

import psycopg


def _one(conn: psycopg.Connection[Any], sql: str, *args: Any) -> Any:
    row = conn.execute(sql, args).fetchone()
    return row[0] if row else None


def _all(conn: psycopg.Connection[Any], sql: str, *args: Any) -> list[tuple[Any, ...]]:
    return list(conn.execute(sql, args).fetchall())


def wait_outbox_drained(dsn: str, timeout: float = 120) -> float:
    """Seconds until no undispatched outbox rows remain (or timeout)."""
    t0 = time.monotonic()
    with psycopg.connect(dsn, autocommit=True) as conn:
        while time.monotonic() - t0 < timeout:
            if _one(conn, "select count(*) from platform_outbox where dispatched_at is null") == 0:
                return time.monotonic() - t0
            time.sleep(0.25)
    return float("nan")


def orders_without_tickets(dsn: str, tenant_id: str) -> int:
    with psycopg.connect(dsn, autocommit=True) as conn:
        return int(
            _one(
                conn,
                """select count(*) from ordering_orders o
                   where o.tenant_id = %s and o.status not in ('REJECTED','CANCELLED','DRAFT')
                     and not exists (select 1 from kitchen_tickets t where t.order_id = o.id)""",
                tenant_id,
            )
        )


def check_all(dsn: str, tenant_id: str, reports: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Returns {"ok": bool, "checks": {name: {"ok": bool, ...}}}."""
    checks: dict[str, dict[str, Any]] = {}
    with psycopg.connect(dsn, autocommit=True) as conn:
        t = tenant_id
        checks["orders_have_kitchen_tickets"] = {
            "orders": _one(conn, "select count(*) from ordering_orders where tenant_id=%s", t),
            "missing": orders_without_tickets(dsn, t),
        }
        checks["orders_have_kitchen_tickets"]["ok"] = checks["orders_have_kitchen_tickets"]["missing"] == 0

        # every order line routed to at least one ticket item
        missing_items = _one(
            conn,
            """select count(*) from ordering_order_items oi join ordering_orders o on o.id = oi.order_id
               where o.tenant_id=%s and o.status not in ('REJECTED','CANCELLED')
                 and not exists (select 1 from kitchen_ticket_items ti where ti.order_item_id = oi.id)""",
            t,
        )
        checks["order_items_routed"] = {"missing": missing_items, "ok": missing_items == 0}

        # duplicate idempotent submits must not create duplicate orders: one order per key is
        # enforced by the idempotency store; here: no two orders with identical number/location
        dup_numbers = _one(
            conn,
            """select count(*) from (select location_id, number from ordering_orders where tenant_id=%s
               group by 1,2 having count(*)>1) x""",
            t,
        )
        checks["order_numbers_unique"] = {"duplicates": dup_numbers, "ok": dup_numbers == 0}

        # payments: succeeded at most once per payment and once per bill (single-payer flow)
        multi_success_events = _one(
            conn,
            """select count(*) from (select aggregate_id from platform_outbox
               where tenant_id=%s and event_type='payment.succeeded.v1' group by 1 having count(*)>1) x""",
            t,
        )
        bills_multi_paid = _one(
            conn,
            """select count(*) from (select bill_id from payments_payments where tenant_id=%s
               and status in ('SUCCEEDED','PARTIALLY_REFUNDED','REFUNDED') group by 1 having count(*)>1) x""",
            t,
        )
        bill_payment_rows_dup = _one(
            conn,
            """select count(*) from (select payment_id from billing_bill_payments where tenant_id=%s
               group by 1 having count(*)>1) x""",
            t,
        )
        checks["payment_succeeded_once"] = {
            "payments_with_multiple_succeeded_events": multi_success_events,
            "bills_with_multiple_succeeded_payments": bills_multi_paid,
            "payments_applied_twice_to_bill": bill_payment_rows_dup,
            "ok": multi_success_events == 0 and bills_multi_paid == 0 and bill_payment_rows_dup == 0,
        }

        # bill ledger: settled bills are paid exactly; paid amount = sum of applied payments
        bad_settled = _one(
            conn,
            """select count(*) from billing_bills where tenant_id=%s and status='SETTLED'
               and paid_minor <> total_minor""",
            t,
        )
        ledger_mismatch = _one(
            conn,
            """select count(*) from billing_bills b where b.tenant_id=%s and b.paid_minor <>
               coalesce((select sum(bp.amount_minor) from billing_bill_payments bp
                         where bp.bill_id=b.id and bp.applied), 0)""",
            t,
        )
        succeeded_not_settled = _one(
            conn,
            """select count(*) from billing_bills b where b.tenant_id=%s and b.status <> 'SETTLED'
               and exists (select 1 from payments_payments p
                           where p.bill_id=b.id and p.status='SUCCEEDED')""",
            t,
        )
        checks["bills_consistent"] = {
            "settled_with_paid_ne_total": bad_settled,
            "paid_ne_sum_of_payments": ledger_mismatch,
            "succeeded_payment_but_bill_not_settled": succeeded_not_settled,
            "ok": bad_settled == 0 and ledger_mismatch == 0 and succeeded_not_settled == 0,
        }

        webhook = dict(
            _all(
                conn,
                "select outcome, count(*) from payments_webhook_events "
                "where tenant_id=%s or tenant_id is null group by 1",
                t,
            )
        )
        checks["webhook_outcomes"] = {"outcomes": webhook, "ok": "processing" not in webhook}

        # tables / sessions
        table_states = dict(
            _all(conn, "select status, count(*) from tables_tables where tenant_id=%s group by 1", t)
        )
        checks["table_states"] = {"states": table_states, "ok": True}

        open_tasks = dict(
            _all(
                conn,
                "select kind, count(*) from tasks_tasks where tenant_id=%s and status not in "
                "('COMPLETED','CANCELLED') group by 1",
                t,
            )
        )
        checks["open_tasks"] = {"by_kind": open_tasks, "ok": True}

        dead = _one(
            conn, "select count(*) from platform_delivery_failures where dead_lettered_at is not null"
        )
        retrying = _one(
            conn, "select count(*) from platform_delivery_failures where dead_lettered_at is null"
        )
        checks["no_dead_letters"] = {"dead_lettered": dead, "retrying": retrying, "ok": dead == 0}
        pending = _one(conn, "select count(*) from platform_outbox where dispatched_at is null")
        checks["outbox_drained"] = {"pending": pending, "ok": pending == 0}

        if reports:
            mism = []
            for loc_id, rep in reports.items():
                amount, tips = conn.execute(
                    """select coalesce(sum(amount_minor),0), coalesce(sum(tip_minor),0)
                       from payments_payments where tenant_id=%s and location_id=%s
                       and status in ('SUCCEEDED','PARTIALLY_REFUNDED','REFUNDED')""",
                    (t, loc_id),
                ).fetchone() or (0, 0)
                settled = _one(
                    conn,
                    "select count(*) from billing_bills where tenant_id=%s and location_id=%s "
                    "and status='SETTLED'",
                    t,
                    loc_id,
                )
                pay = rep.get("payments", {})
                row = {
                    "location": loc_id,
                    "db_amount_minor": int(amount),
                    "report_amount_minor": pay.get("amount_minor"),
                    "db_tips_minor": int(tips),
                    "report_tips_minor": pay.get("tips_minor"),
                    "db_bills_settled": settled,
                    "report_bills_settled": pay.get("bills_settled_count"),
                }
                if (
                    pay.get("bills_settled_count") != settled
                    or pay.get("amount_minor") != row["db_amount_minor"]
                    or pay.get("tips_minor") != row["db_tips_minor"]
                ):
                    mism.append(row)
                checks.setdefault("report_vs_db", {"rows": []})["rows"].append(row)
            checks["report_vs_db"]["mismatches"] = len(mism)
            checks["report_vs_db"]["ok"] = not mism
    return {"ok": all(c.get("ok", True) for c in checks.values()), "checks": checks}
