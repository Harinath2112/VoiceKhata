"""Pydantic schemas for Round 3 multi-shop business APIs."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

SupportedLang = Literal["en-IN", "hi-IN", "te-IN", "kn-IN", "ta-IN"]
TxKind = Literal["CREDIT", "PAYMENT"]
ChannelKind = Literal["WHATSAPP", "SMS"]


class R3CustomerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    phone: str = Field(default="", max_length=20)
    address: str = Field(default="", max_length=240)
    preferred_language: SupportedLang = "en-IN"
    whatsapp_opted_in: bool = False
    sms_opted_in: bool = False


class R3CustomerUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=20)
    address: Optional[str] = Field(default=None, max_length=240)
    preferred_language: Optional[SupportedLang] = None


class R3ConsentUpdate(BaseModel):
    whatsapp_opted_in: Optional[bool] = None
    sms_opted_in: Optional[bool] = None
    expected_phone: Optional[str] = Field(default=None, max_length=20)


class R3CustomerOut(BaseModel):
    id: int
    shop_id: int
    name: str
    normalized_name: str
    phone: str
    address: str
    preferred_language: str
    balance_paise: int
    balance_display: str
    whatsapp_opted_in: bool
    sms_opted_in: bool
    messaging_eligible: bool = False
    is_archived: bool
    last_tx_at: Optional[str] = None
    created_at: str
    updated_at: str


class R3DuplicateWarningOut(BaseModel):
    customer_id: int
    name: str
    phone: str
    balance_paise: int
    balance_display: str
    is_archived: bool
    match_reason: Literal["EXACT_PHONE", "EXACT_NAME", "SIMILAR_NAME"]


class R3CustomerDirectorySummaryOut(BaseModel):
    total_active_customers: int
    total_archived_customers: int
    outstanding_customers_count: int
    settled_customers_count: int
    total_outstanding_paise: int
    total_outstanding_display: str
    archived_outstanding_paise: int
    archived_outstanding_display: str


class R3CustomerDirectoryOut(BaseModel):
    items: list[R3CustomerOut]
    total_count: int
    page: int
    page_size: int
    total_pages: int
    summary: R3CustomerDirectorySummaryOut


class R3CustomerFinancialSummaryOut(BaseModel):
    total_credit_paise: int
    total_credit_display: str
    total_payment_paise: int
    total_payment_display: str
    current_balance_paise: int
    current_balance_display: str
    transaction_count: int
    last_credit_at: Optional[str] = None
    last_payment_at: Optional[str] = None
    last_tx_at: Optional[str] = None


class R3TransactionOut(BaseModel):
    id: int
    shop_id: int
    customer_id: int
    customer_name: str
    tx_type: str
    amount_paise: int
    amount_display: str
    note: str
    source: str
    raw_transcript: str
    client_tx_id: Optional[str] = None
    reverses_tx_id: Optional[int] = None
    created_by_user_id: Optional[int] = None
    created_by_name: str = ""
    running_balance_paise: Optional[int] = None
    running_balance_display: str = ""
    is_reversed: bool = False
    reversed_by_tx_id: Optional[int] = None
    created_at: str
    duplicate_prevented: bool = False


class R3ReversalPreviewRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=200)
    client_tx_id: Optional[str] = Field(default=None, max_length=64)


class R3ReversalPreviewOut(BaseModel):
    shop_id: int
    customer_id: int
    customer_name: str
    original_tx_id: int
    original_tx_type: TxKind
    amount_paise: int
    amount_display: str
    current_balance_paise: int
    projected_balance_paise: int
    projected_balance_display: str
    reason: str
    client_tx_id: str
    confirmation_token: str
    expires_in_seconds: int


class R3ReversalCommitRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=200)
    client_tx_id: str = Field(..., min_length=1, max_length=64)
    confirmation_token: str = Field(..., min_length=10)


class R3TransactionDetailOut(BaseModel):
    transaction: R3TransactionOut
    previous_balance_paise: Optional[int] = None
    previous_balance_display: str = ""
    balance_after_paise: Optional[int] = None
    balance_after_display: str = ""
    original_tx_id: Optional[int] = None
    reversed_by_tx_id: Optional[int] = None
    is_reversed: bool = False
    reversal_reason: str = ""
    receipt_reference: str
    receipt_disclaimer: str


class R3CustomerDetailOut(BaseModel):
    customer: R3CustomerOut
    transactions: list[R3TransactionOut]
    financial_summary: Optional[R3CustomerFinancialSummaryOut] = None
    total_transactions: int = 0
    page: int = 1
    page_size: int = 25
    total_pages: int = 1
    duplicate_warnings: list[R3DuplicateWarningOut] = []


class R3TransactionPreviewRequest(BaseModel):
    customer_id: int = Field(..., ge=1)
    tx_type: TxKind
    amount_rupees: Optional[Decimal | str | int] = Field(default=None)
    amount_paise: Optional[int] = Field(default=None, gt=0)
    note: str = Field(default="", max_length=240)
    source: str = Field(default="MANUAL", max_length=16)
    raw_transcript: str = Field(default="", max_length=500)
    client_tx_id: Optional[str] = Field(default=None, max_length=64)

    @field_validator("amount_rupees", mode="before")
    @classmethod
    def reject_bool_amount(cls, v: object) -> object:
        if isinstance(v, (bool, float)):
            raise ValueError("Boolean and float values are not permitted for amount_rupees.")
        return v

    @field_validator("amount_paise", mode="before")
    @classmethod
    def reject_bool_paise(cls, v: object) -> object:
        if isinstance(v, (bool, float)):
            raise ValueError("Boolean and float values are not permitted for amount_paise.")
        return v


class R3TransactionPreviewOut(BaseModel):
    shop_id: int
    customer_id: int
    customer_name: str
    tx_type: TxKind
    amount_paise: int
    amount_display: str
    current_balance_paise: int
    projected_balance_paise: int
    projected_balance_display: str
    client_tx_id: str
    confirmation_token: str
    expires_in_seconds: int
    warning: Optional[str] = None


class R3TransactionCommitRequest(BaseModel):
    customer_id: int = Field(..., ge=1)
    tx_type: TxKind
    amount_paise: int = Field(..., gt=0)
    note: str = Field(default="", max_length=240)
    source: str = Field(default="MANUAL", max_length=16)
    raw_transcript: str = Field(default="", max_length=500)
    client_tx_id: str = Field(..., min_length=1, max_length=64)
    confirmation_token: str = Field(..., min_length=10)

    @field_validator("amount_paise", mode="before")
    @classmethod
    def reject_bool_commit_paise(cls, v: object) -> object:
        if isinstance(v, (bool, float)):
            raise ValueError("Boolean and float values are not permitted for amount_paise.")
        return v


class R3TransactionCancelRequest(BaseModel):
    client_tx_id: str = Field(..., min_length=1, max_length=64)
    confirmation_token: str = Field(..., min_length=10)


class R3TransactionCancelOut(BaseModel):
    cancelled: bool
    client_tx_id: str
    message: str


class R3DashboardSummaryOut(BaseModel):
    shop_id: int
    shop_name: str
    shop_location: str
    default_language: str
    timezone: str
    role: str
    shop_context_version: int
    total_outstanding_paise: int
    total_outstanding_display: str
    total_credit_today_paise: int
    total_credit_today_display: str
    total_payments_today_paise: int
    total_payments_today_display: str
    customers_count: int
    customers_with_dues_count: int
    transactions_today_count: int
    top_dues: list[R3CustomerOut]
    recent_transactions: list[R3TransactionOut]


class R3VoiceParseRequest(BaseModel):
    transcript: str = Field(..., min_length=1, max_length=500)
    language: str = Field(default="en-IN", max_length=16)
    selected_customer_id: Optional[int] = Field(default=None, ge=1)
    disambiguation_token: Optional[str] = Field(default=None, max_length=4096)
    context_token: Optional[str] = Field(default=None, max_length=4096)
    clear_context: bool = False


class R3QueryCustomerItem(BaseModel):
    customer_id: int
    name: str
    phone: str = ""
    balance_paise: int
    balance_display: str
    is_archived: bool = False
    last_tx_at: Optional[str] = None
    last_payment_at: Optional[str] = None
    note: str = ""


class R3QueryDateRangeSummary(BaseModel):
    period_label: str
    start_date: str
    end_date: str
    timezone: str
    gross_credit_paise: int
    gross_credit_display: str
    gross_payment_paise: int
    gross_payment_display: str
    net_credit_paise: int
    net_credit_display: str
    net_payment_paise: int
    net_payment_display: str
    tx_count: int


class R3QueryComparisonSummary(BaseModel):
    metric_key: str
    metric_label: str
    first_period_label: str
    first_start_date: str
    first_end_date: str
    first_amount_paise: int
    first_amount_display: str
    second_period_label: str
    second_start_date: str
    second_end_date: str
    second_amount_paise: int
    second_amount_display: str
    difference_paise: int
    difference_display: str
    direction: Literal["higher", "lower", "equal"]
    percentage_change_display: Optional[str] = None
    unequal_lengths: bool = False
    comparison_note: Optional[str] = None


class R3StructuredQueryResult(BaseModel):
    query_intent: str
    result_kind: Literal[
        "amount",
        "count",
        "ranking",
        "customers",
        "transactions",
        "date_summary",
        "comparison",
        "customer_detail",
        "guidance",
        "clarification",
        "empty",
        "unsupported",
    ]
    headline: str
    text_reply: str
    spoken_reply: str
    amount_paise: Optional[int] = None
    amount_display: Optional[str] = None
    count_value: Optional[int] = None
    total_matches: int = 0
    displayed_count: int = 0
    date_range_label: Optional[str] = None
    applied_filters: dict[str, str] = Field(default_factory=dict)
    customer_ids: list[int] = Field(default_factory=list)
    customers: list[R3QueryCustomerItem] = Field(default_factory=list)
    transactions: list[R3TransactionOut] = Field(default_factory=list)
    date_summary: Optional[R3QueryDateRangeSummary] = None
    comparison: Optional[R3QueryComparisonSummary] = None
    guidance_steps: list[str] = Field(default_factory=list)
    used_context: bool = False
    has_tie: bool = False
    suggested_followups: list[str] = Field(default_factory=list)


class R3ConversationContextSummary(BaseModel):
    active_customer_id: Optional[int] = None
    active_customer_name: Optional[str] = None
    last_intent: Optional[str] = None
    last_metric: Optional[str] = None
    last_period: Optional[str] = None
    expires_at: Optional[int] = None


class R3VoiceParseOut(BaseModel):
    shop_id: int
    shop_context_version: int
    intent: str
    confidence: float
    language_detected: str
    transcript: str
    parsed: dict
    assistant_reply: str
    spoken_reply: str
    can_commit: bool
    confirmation_prompt: Optional[str] = None
    confirmation_token: Optional[str] = None
    disambiguation_token: Optional[str] = None
    client_tx_id: Optional[str] = None
    current_balance_paise: Optional[int] = None
    projected_balance_paise: Optional[int] = None
    history_transactions: list[R3TransactionOut] = Field(default_factory=list)
    query_result: Optional[R3StructuredQueryResult] = None
    context_token: Optional[str] = None
    conversation_context: Optional[R3ConversationContextSummary] = None
    context_expired: bool = False
    context_invalidated: bool = False
    used_context: bool = False


class R3VoiceCustomerCommitRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    preferred_language: str = Field(default="en-IN", max_length=16)
    client_tx_id: str = Field(..., min_length=1, max_length=64)
    confirmation_token: str = Field(..., min_length=10, max_length=2048)
    raw_transcript: Optional[str] = Field(default=None, max_length=500)


class R3VoiceCustomerCommitOut(BaseModel):
    customer: R3CustomerOut
    duplicate_prevented: bool = False


class R3ReminderSettingsUpdate(BaseModel):
    auto_reminders_enabled: Optional[bool] = None
    reminder_time_local: Optional[str] = Field(default=None, min_length=5, max_length=5)
    timezone: Optional[str] = Field(default=None, min_length=3, max_length=64)
    reminder_sms_enabled: Optional[bool] = None
    reminder_whatsapp_enabled: Optional[bool] = None
    reminder_mode: Optional[Literal["MANUAL_SMS", "SIMULATION"]] = None


class R3ReminderSettingsOut(BaseModel):
    shop_id: int
    auto_reminders_enabled: bool
    reminder_time_local: str
    timezone: str
    reminder_sms_enabled: bool
    reminder_whatsapp_enabled: bool
    reminder_mode: str = "MANUAL_SMS"
    next_scheduled_period: str
    next_scheduled_at_utc: str
    simulation_mode: bool = True
    catchup_hours: int = 48


class R3ReminderMonthlySummaryOut(BaseModel):
    billing_period: str
    eligible_customers_count: int
    eligible_sms_jobs_count: int
    eligible_whatsapp_jobs_count: int
    total_eligible_outstanding_paise: int
    total_eligible_outstanding_display: str
    simulated_count: int
    pending_count: int
    retry_pending_count: int
    failed_count: int
    skipped_or_cancelled_count: int
    is_simulated: bool = True


class R3ReminderDispatchRequest(BaseModel):
    billing_period: Optional[str] = Field(default=None, max_length=16)
    channel: ChannelKind = "WHATSAPP"
    customer_ids: Optional[list[int]] = None


class R3ReminderPreviewItemOut(BaseModel):
    customer_id: int
    customer_name: str
    phone: str
    masked_phone: str = ""
    preferred_language: str
    balance_paise: int
    balance_display: str
    whatsapp_opted_in: bool
    sms_opted_in: bool
    eligible_whatsapp: bool
    eligible_sms: bool
    whatsapp_reason: str = ""
    sms_reason: str = ""
    message_text: str
    sms_message_text: str = ""


class R3ManualSmsItemOut(BaseModel):
    log_id: Optional[int] = None
    customer_id: int
    customer_name: str
    masked_phone: str
    billing_period: str
    channel: str = "SMS"
    delivery_namespace: str = "MANUAL_SMS"
    status: str
    eligible: bool
    eligibility_reason: str
    current_balance_paise: int
    current_balance_display: str
    planned_amount_paise: Optional[int] = None
    reported_amount_paise: Optional[int] = None
    reported_amount_display: Optional[str] = None
    message_text: str
    message_language: str
    consent_revision: Optional[int] = None
    prepared_at: Optional[str] = None
    handoff_requested_at: Optional[str] = None
    user_reported_sent_at: Optional[str] = None
    status_reason: Optional[str] = None
    is_stale: bool = False
    stale_reason: Optional[str] = None
    sms_uri: Optional[str] = None
    updated_at: str


class R3ManualSmsListOut(BaseModel):
    shop_id: int
    billing_period: str
    reminder_mode: str
    due_count: int
    prepared_count: int
    handoff_requested_count: int
    user_reported_sent_count: int
    skipped_count: int
    cancelled_count: int
    ineligible_count: int
    expired_count: int
    eligible_count: int
    total_eligible_amount_paise: int
    total_eligible_amount_display: str
    items: list[R3ManualSmsItemOut]


class R3ManualSmsCatchupRequest(BaseModel):
    billing_period: Optional[str] = Field(default=None, max_length=16)


class R3ManualSmsCatchupOut(BaseModel):
    billing_period: str
    created_due_count: int
    expired_count: int
    marked_ineligible_count: int
    auto_reminders_enabled: bool


class R3ManualSmsPrepareRequest(BaseModel):
    billing_period: Optional[str] = Field(default=None, max_length=16)
    custom_message: Optional[str] = Field(default=None, max_length=480)


class R3ManualSmsHandoffRequest(BaseModel):
    expected_balance_paise: Optional[int] = Field(default=None, ge=0)
    expected_message_text: Optional[str] = Field(default=None, max_length=500)


class R3ManualSmsSkipCancelRequest(BaseModel):
    action: Literal["SKIP", "CANCEL"] = "SKIP"
    reason: str = Field(default="", max_length=120)


class R3ReminderDispatchOut(BaseModel):
    job_id: int
    shop_id: int
    billing_period: str
    channel: ChannelKind
    total_targeted: int
    sent_count: int
    skipped_count: int
    is_simulated: bool
    simulation_notice: str
    items: list[dict]


class R3ReminderLogOut(BaseModel):
    id: int
    job_id: int
    shop_id: int
    customer_id: int
    customer_name: str
    masked_phone: str = ""
    billing_period: str
    channel: str
    delivery_namespace: str = "SIMULATION"
    processing_origin: str = "MANUAL"
    consent_revision: int = 1
    status: str
    attempt_count: int = 1
    next_retry_at: Optional[str] = None
    last_attempt_at: Optional[str] = None
    completed_at: Optional[str] = None
    error_message: Optional[str] = None
    eligibility_reason: Optional[str] = None
    planned_amount_paise: Optional[int] = None
    processed_amount_paise: Optional[int] = None
    message_language: str = "en-IN"
    template_version: str = "v1"
    provider_name: Optional[str] = None
    provider_message_id: Optional[str] = None
    outcome_code: Optional[str] = None
    is_simulated: bool
    message_text: str
    created_at: str


class R3ReminderAttemptOut(BaseModel):
    id: int
    log_id: int
    shop_id: int
    channel: str
    delivery_namespace: str
    attempt_id: str
    attempt_number: int
    provider_name: str
    status: str
    provider_message_id: Optional[str] = None
    outcome_code: Optional[str] = None
    retryable: bool = False
    started_at: str
    completed_at: Optional[str] = None


class R3ShopSettingsUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    location: Optional[str] = Field(default=None, max_length=200)
    default_language: Optional[SupportedLang] = None
    timezone: Optional[str] = Field(default=None, min_length=3, max_length=64)


class R3ShopSettingsOut(BaseModel):
    shop_id: int
    name: str
    location: str
    default_language: str
    timezone: str
    status: str
    role: str
