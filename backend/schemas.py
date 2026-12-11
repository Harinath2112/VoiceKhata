"""Pydantic schemas for VoiceKhata API requests and responses."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .models import TransactionType, VoiceIntent, rupees_to_paise


class HealthOut(BaseModel):
    status: str
    shop_name: str
    db_path: str
    customers_count: int
    transactions_count: int


class CustomerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=32)
    preferred_language: str = Field(default="en-IN", max_length=16)
    reminder_consent: bool = Field(default=True)
    notes: str = Field(default="", max_length=500)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if not cleaned:
            raise ValueError("Customer name cannot be empty.")
        return cleaned


class CustomerUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=32)
    preferred_language: Optional[str] = Field(default=None, max_length=16)
    reminder_consent: Optional[bool] = Field(default=None)
    notes: Optional[str] = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def clean_optional_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = " ".join(v.strip().split())
        if not cleaned:
            raise ValueError("Customer name cannot be empty.")
        return cleaned


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    phone: Optional[str]
    preferred_language: str
    reminder_consent: bool
    balance_paise: int
    balance_rupees: str
    balance_display: str
    notes: str
    created_at: str
    updated_at: str


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    client_tx_id: str
    customer_id: int
    customer_name: str
    tx_type: TransactionType
    amount_paise: int
    amount_rupees: str
    amount_display: str
    balance_after_paise: int
    balance_after_display: str
    note: str
    source: str
    raw_transcript: Optional[str]
    language_hint: Optional[str]
    created_at: str
    duplicate_prevented: bool = False


class CustomerDetailOut(BaseModel):
    customer: CustomerOut
    transactions: list[TransactionOut]
    total_credit_paise: int
    total_credit_display: str
    total_paid_paise: int
    total_paid_display: str


class TransactionCreate(BaseModel):
    """Request payload to commit a confirmed ledger transaction."""

    client_tx_id: str = Field(..., min_length=4, max_length=128)
    customer_id: Optional[int] = Field(default=None, ge=1)
    customer_name: Optional[str] = Field(default=None, max_length=120)
    customer_phone: Optional[str] = Field(default=None, max_length=32)
    preferred_language: str = Field(default="en-IN", max_length=16)
    tx_type: TransactionType
    amount_paise: Optional[int] = Field(default=None, gt=0)
    amount_rupees: Optional[Decimal | str | int] = Field(default=None)
    note: str = Field(default="", max_length=300)
    source: Literal["voice", "manual"] = "manual"
    raw_transcript: Optional[str] = Field(default=None, max_length=500)
    language_hint: Optional[str] = Field(default=None, max_length=16)

    @field_validator("amount_rupees", mode="before")
    @classmethod
    def reject_float_rupees(cls, v: object) -> object:
        if isinstance(v, (bool, float)):
            raise ValueError("Pass amount_rupees as string/Decimal/int without bool/float.")
        return v

    @field_validator("amount_paise", mode="before")
    @classmethod
    def reject_bool_or_float_paise(cls, v: object) -> object:
        if isinstance(v, (bool, float)):
            raise ValueError("amount_paise must be an integer without bool/float coercion.")
        return v

    @model_validator(mode="after")
    def validate_amount_and_customer(self) -> "TransactionCreate":
        if self.amount_paise is None and self.amount_rupees is None:
            raise ValueError("Provide either amount_paise or amount_rupees.")
        if self.amount_paise is None and self.amount_rupees is not None:
            paise = rupees_to_paise(self.amount_rupees)
            if paise <= 0:
                raise ValueError("Transaction amount must be greater than zero.")
            self.amount_paise = paise
        if self.customer_id is None and (not self.customer_name or not self.customer_name.strip()):
            raise ValueError("Provide either an existing customer_id or a customer_name.")
        return self


class VoiceParseRequest(BaseModel):
    transcript: str = Field(..., min_length=1, max_length=500)
    language: str = Field(default="en-IN", max_length=16)


class CandidateCustomer(BaseModel):
    id: int
    name: str
    phone: Optional[str]
    preferred_language: str
    balance_paise: int
    balance_display: str
    match_score: float
    match_reason: str


class ParsedDraft(BaseModel):
    intent: VoiceIntent
    tx_type: Optional[TransactionType] = None
    customer_name: Optional[str] = None
    customer_phone: Optional[str] = None
    matched_customer_id: Optional[int] = None
    amount_paise: Optional[int] = None
    amount_rupees: Optional[str] = None
    amount_display: Optional[str] = None
    current_balance_paise: Optional[int] = None
    current_balance_display: Optional[str] = None
    projected_balance_paise: Optional[int] = None
    projected_balance_display: Optional[str] = None
    note: str = ""
    language_detected: str = "en-IN"
    is_new_customer: bool = False


class DeleteCustomerOut(BaseModel):
    deleted_id: int
    deleted_name: str
    previous_balance_paise: int
    previous_balance_display: str


class VoiceParseResponse(BaseModel):
    raw_transcript: str
    normalized_transcript: str
    intent: VoiceIntent
    confidence: float
    requires_confirmation: bool
    needs_disambiguation: bool
    can_commit: bool
    parsed: ParsedDraft
    candidates: list[CandidateCustomer]
    recent_transactions: list[TransactionOut] = []
    warnings: list[str]
    tts_prompt: str
    suggested_client_tx_id: str


class DashboardSummary(BaseModel):
    shop_name: str
    total_customers: int
    customers_with_dues: int
    today_transactions_count: int
    today_credit_paise: int
    today_credit_display: str
    today_payments_paise: int
    today_payments_display: str
    total_receivable_paise: int
    total_receivable_display: str
    total_advance_paise: int
    total_advance_display: str
    total_credit_issued_paise: int
    total_credit_issued_display: str
    total_payments_collected_paise: int
    total_payments_collected_display: str
    recent_transactions: list[TransactionOut]
    top_debtors: list[CustomerOut]


class ShopSettingsUpdate(BaseModel):
    shop_name: str = Field(..., min_length=1, max_length=120)

    @field_validator("shop_name")
    @classmethod
    def clean_shop_name(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if not cleaned:
            raise ValueError("Shop name cannot be empty.")
        return cleaned


class ShopSettingsOut(BaseModel):
    shop_name: str


class ReminderPreviewRequest(BaseModel):
    customer_ids: Optional[list[int]] = None
    language_override: Optional[str] = Field(default=None, max_length=16)
    channel: Literal["whatsapp_preview", "sms_preview"] = "whatsapp_preview"
    min_balance_paise: int = Field(default=100, ge=0)
    respect_consent: bool = True


class ReminderPreviewItem(BaseModel):
    customer_id: int
    customer_name: str
    phone: Optional[str]
    language: str
    channel: str
    balance_paise: int
    balance_display: str
    message_text: str
    is_simulated: bool = True


class ReminderBatchOut(BaseModel):
    is_simulated: bool = True
    simulation_notice: str
    shop_name: str
    total_recipients: int
    skipped_unconsented_count: int = 0
    total_outstanding_paise: int
    total_outstanding_display: str
    previews: list[ReminderPreviewItem]


class ReminderLogOut(BaseModel):
    id: int
    customer_id: int
    customer_name: str
    channel: str
    language: str
    balance_paise: int
    balance_display: str
    message_text: str
    is_simulated: bool
    created_at: str


class TtsSynthesisRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=600)
    language: str = Field(default="te-IN", max_length=16)


class TtsStatusOut(BaseModel):
    available: bool
    engine: Optional[str] = None
    voices: list[str] = []
