"""Simulated monthly payment reminder preview and audit log service.

Clearly marks all previews and dispatches as local simulations (no external
WhatsApp/SMS API keys required).
"""

from __future__ import annotations

from .database import Database, utc_now_iso
from .models import format_inr
from .schemas import (
    ReminderBatchOut,
    ReminderLogOut,
    ReminderPreviewItem,
    ReminderPreviewRequest,
)

SIMULATION_NOTICE = (
    "SIMULATION PREVIEW ONLY: No external SMS or WhatsApp messages are sent. "
    "You can copy or log these monthly reminders locally."
)


class ReminderService:
    """Builds localized monthly reminder previews for customers with dues."""

    def __init__(self, db: Database, shop_name: str) -> None:
        self.db = db
        self.shop_name = shop_name

    @staticmethod
    def render_message(
        customer_name: str,
        balance_display: str,
        language: str,
        shop_name: str,
    ) -> str:
        """Render a polite monthly reminder message in English, Hindi, or Telugu."""
        lang = (language or "en-IN").lower()
        if lang.startswith("hi"):
            return (
                f"Namaste {customer_name} ji, {shop_name} mein aapka is mahine ka "
                f"khata baaki {balance_display} hai. Suvidha anusar bhugtan karein. Dhanyavaad!"
            )
        if lang.startswith("te"):
            return (
                f"Namaskaram {customer_name} garu, {shop_name} lo mee ee nela "
                f"khata baki {balance_display} undi. Mee veelu batti chellinchagalaru. Dhanyavaadalu!"
            )
        return (
            f"Hello {customer_name}, your monthly khata balance at {shop_name} is "
            f"{balance_display}. Please settle at your convenience. Thank you!"
        )

    def generate_previews(self, payload: ReminderPreviewRequest) -> ReminderBatchOut:
        """Generate simulated reminder previews without mutating balances."""
        sql = "SELECT * FROM customers WHERE balance_paise >= ?"
        params: list[object] = [payload.min_balance_paise]

        if payload.customer_ids:
            placeholders = ",".join("?" for _ in payload.customer_ids)
            sql += f" AND id IN ({placeholders})"
            params.extend(payload.customer_ids)

        sql += " ORDER BY balance_paise DESC, name ASC"

        with self.db.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
            shop_row = conn.execute(
                "SELECT value FROM shop_settings WHERE key = 'shop_name'"
            ).fetchone()
            effective_shop_name = str(shop_row["value"]) if shop_row else self.shop_name

        previews: list[ReminderPreviewItem] = []
        total_outstanding = 0
        skipped_unconsented = 0
        for row in rows:
            bal = int(row["balance_paise"])
            if bal <= 0:
                continue
            if payload.respect_consent and not bool(row["reminder_consent"]):
                skipped_unconsented += 1
                continue
            total_outstanding += bal
            lang = payload.language_override or str(row["preferred_language"])
            bal_display = format_inr(bal)
            msg = self.render_message(
                customer_name=str(row["name"]),
                balance_display=bal_display,
                language=lang,
                shop_name=effective_shop_name,
            )
            previews.append(
                ReminderPreviewItem(
                    customer_id=int(row["id"]),
                    customer_name=str(row["name"]),
                    phone=row["phone"],
                    language=lang,
                    channel=payload.channel,
                    balance_paise=bal,
                    balance_display=bal_display,
                    message_text=msg,
                    is_simulated=True,
                )
            )

        return ReminderBatchOut(
            is_simulated=True,
            simulation_notice=SIMULATION_NOTICE,
            shop_name=effective_shop_name,
            total_recipients=len(previews),
            skipped_unconsented_count=skipped_unconsented,
            total_outstanding_paise=total_outstanding,
            total_outstanding_display=format_inr(total_outstanding),
            previews=previews,
        )

    def log_simulated_dispatch(self, payload: ReminderPreviewRequest) -> ReminderBatchOut:
        """Record simulated reminder previews into reminder_logs for demo audit."""
        batch = self.generate_previews(payload)
        if not batch.previews:
            return batch

        now = utc_now_iso()
        with self.db.transaction(immediate=True) as conn:
            for item in batch.previews:
                conn.execute(
                    """
                    INSERT INTO reminder_logs (
                        customer_id, channel, language, balance_paise,
                        message_text, is_simulated, created_at
                    ) VALUES (?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        item.customer_id,
                        item.channel,
                        item.language,
                        item.balance_paise,
                        item.message_text,
                        now,
                    ),
                )
        return batch

    def list_logs(self, limit: int = 25) -> list[ReminderLogOut]:
        """Return recent simulated reminder log entries."""
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT r.*, c.name AS customer_name
                FROM reminder_logs r
                JOIN customers c ON c.id = r.customer_id
                ORDER BY r.created_at DESC, r.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        return [
            ReminderLogOut(
                id=int(r["id"]),
                customer_id=int(r["customer_id"]),
                customer_name=str(r["customer_name"]),
                channel=str(r["channel"]),
                language=str(r["language"]),
                balance_paise=int(r["balance_paise"]),
                balance_display=format_inr(int(r["balance_paise"])),
                message_text=str(r["message_text"]),
                is_simulated=bool(r["is_simulated"]),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]
