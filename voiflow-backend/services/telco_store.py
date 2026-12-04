"""SQLite-backed Telco Account, Recharge, and Support Ticket store.

Replaces Phase 1's hardcoded prompt data with persistent state and
OpenAI-compatible tool definitions for Groq function calling.
"""

import os
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from config import DB_PATH, DEFAULT_CALLER_PHONE

RECHARGE_PLANS = {
    "199": {"price": 199.0, "data_gb_day": 1.0, "validity_days": 24, "name": "199 Smart Pack"},
    "299": {"price": 299.0, "data_gb_day": 1.5, "validity_days": 28, "name": "299 Unlimited 5G"},
    "499": {"price": 499.0, "data_gb_day": 2.0, "validity_days": 56, "name": "499 Value 5G"},
    "799": {"price": 799.0, "data_gb_day": 2.5, "validity_days": 84, "name": "799 Long-Term 5G"},
}


class TelcoStore:
    """Thread-safe lightweight SQLite store for subscriber accounts and tickets."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        db_dir = os.path.dirname(os.path.abspath(self.db_path))
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    phone TEXT PRIMARY KEY,
                    holder_name TEXT NOT NULL,
                    balance_inr REAL NOT NULL,
                    data_remaining_gb REAL NOT NULL,
                    plan_name TEXT NOT NULL,
                    validity_date TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS recharges (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone TEXT NOT NULL,
                    plan_code TEXT NOT NULL,
                    amount_inr REAL NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone TEXT NOT NULL,
                    category TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            cur = conn.execute("SELECT 1 FROM accounts WHERE phone = ?", (DEFAULT_CALLER_PHONE,))
            if cur.fetchone() is None:
                now = datetime.now()
                validity = (now + timedelta(days=24)).strftime("%B %d, %Y")
                conn.execute(
                    """
                    INSERT INTO accounts
                        (phone, holder_name, balance_inr, data_remaining_gb, plan_name, validity_date, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        DEFAULT_CALLER_PHONE,
                        "Mayur Saini",
                        245.50,
                        1.4,
                        "299 Unlimited 5G",
                        validity,
                        now.isoformat(timespec="seconds"),
                    ),
                )
            conn.commit()

    def get_account(self, phone: str = DEFAULT_CALLER_PHONE) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE phone = ?", (phone,)).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM accounts WHERE phone = ?", (DEFAULT_CALLER_PHONE,)
                ).fetchone()
            return dict(row) if row else {}

    def apply_recharge(self, plan_code: str, phone: str = DEFAULT_CALLER_PHONE) -> dict[str, Any]:
        code = str(plan_code).strip().lstrip("₹Rs. ")
        plan = RECHARGE_PLANS.get(code)
        if not plan:
            return {
                "ok": False,
                "error": f"Unknown plan '{plan_code}'. Available plans: {', '.join(RECHARGE_PLANS.keys())}.",
            }

        now = datetime.now()
        new_validity = (now + timedelta(days=plan["validity_days"])).strftime("%B %d, %Y")

        with self._connect() as conn:
            acc = self.get_account(phone)
            target_phone = acc.get("phone", DEFAULT_CALLER_PHONE)
            new_balance = round(float(acc.get("balance_inr", 0.0)) + plan["price"], 2)
            conn.execute(
                """
                UPDATE accounts
                SET balance_inr = ?, data_remaining_gb = ?, plan_name = ?, validity_date = ?, updated_at = ?
                WHERE phone = ?
                """,
                (
                    new_balance,
                    plan["data_gb_day"],
                    plan["name"],
                    new_validity,
                    now.isoformat(timespec="seconds"),
                    target_phone,
                ),
            )
            conn.execute(
                "INSERT INTO recharges (phone, plan_code, amount_inr, created_at) VALUES (?, ?, ?, ?)",
                (target_phone, code, plan["price"], now.isoformat(timespec="seconds")),
            )
            conn.commit()

        return {
            "ok": True,
            "phone": target_phone,
            "plan_name": plan["name"],
            "amount_inr": plan["price"],
            "new_balance_inr": new_balance,
            "daily_data_gb": plan["data_gb_day"],
            "validity_date": new_validity,
        }

    def create_ticket(
        self, category: str, summary: str, phone: str = DEFAULT_CALLER_PHONE
    ) -> dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO tickets (phone, category, summary, status, created_at)
                VALUES (?, ?, ?, 'OPEN', ?)
                """,
                (phone or DEFAULT_CALLER_PHONE, category.strip(), summary.strip(), now),
            )
            conn.commit()
            ticket_id = cur.lastrowid
        return {
            "ok": True,
            "ticket_id": f"VF-{ticket_id:04d}",
            "category": category.strip(),
            "status": "OPEN",
            "created_at": now,
        }

    def list_tickets(self, phone: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if phone:
                rows = conn.execute(
                    "SELECT * FROM tickets WHERE phone = ? ORDER BY id DESC", (phone,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM tickets ORDER BY id DESC").fetchall()
            return [dict(r) for r in rows]


TELCO_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_account_balance",
            "description": "Retrieve the caller's current prepaid balance, daily high-speed data remaining, and validity date.",
            "parameters": {
                "type": "object",
                "properties": {
                    "phone": {"type": "string", "description": "Optional 10-digit subscriber number"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_plan_details",
            "description": "Retrieve the caller's active mobile plan name, daily data quota, and validity.",
            "parameters": {
                "type": "object",
                "properties": {
                    "phone": {"type": "string", "description": "Optional 10-digit subscriber number"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_recharge",
            "description": "Apply a prepaid recharge pack to the subscriber's account. Valid plan codes: 199, 299, 499, 799.",
            "parameters": {
                "type": "object",
                "properties": {
                    "plan_code": {"type": "string", "description": "Recharge pack amount/code: 199, 299, 499, or 799"},
                    "phone": {"type": "string", "description": "Optional 10-digit subscriber number"},
                },
                "required": ["plan_code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_support_ticket",
            "description": "Create a telecom support ticket for network, SIM, or billing issues.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "description": "Issue category, e.g. network, billing, sim"},
                    "summary": {"type": "string", "description": "Short summary of the caller's issue"},
                },
                "required": ["category", "summary"],
            },
        },
    },
]


def execute_telco_tool(store: TelcoStore, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute a telco tool call against the persistent SQLite store."""
    phone = args.get("phone") or DEFAULT_CALLER_PHONE
    if name == "get_account_balance":
        acc = store.get_account(phone)
        return {
            "phone": acc.get("phone"),
            "balance_inr": acc.get("balance_inr"),
            "data_remaining_gb": acc.get("data_remaining_gb"),
            "validity_date": acc.get("validity_date"),
        }
    if name == "get_plan_details":
        acc = store.get_account(phone)
        return {
            "phone": acc.get("phone"),
            "plan_name": acc.get("plan_name"),
            "data_remaining_gb": acc.get("data_remaining_gb"),
            "validity_date": acc.get("validity_date"),
        }
    if name == "apply_recharge":
        return store.apply_recharge(args.get("plan_code", ""), phone=phone)
    if name == "create_support_ticket":
        return store.create_ticket(
            category=args.get("category", "general"),
            summary=args.get("summary", "Caller reported issue"),
            phone=phone,
        )
    return {"ok": False, "error": f"Unknown tool: {name}"}
