"""Pydantic schemas for Phase 16 Financial Reports and Business Analytics."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel

ReportPreset = Literal[
    "today",
    "yesterday",
    "this_week",
    "last_week",
    "this_month",
    "last_month",
    "this_year",
    "last_year",
    "custom",
]

ReportGranularity = Literal["daily", "weekly", "monthly"]

ReportExportType = Literal[
    "overview",
    "balances",
    "customer_activity",
    "transactions",
    "trends",
    "reminders",
]


class ReportMetadataOut(BaseModel):
    report_type: str
    shop_id: int
    shop_name: str
    currency: str = "INR"
    timezone: str
    preset: str
    start_date: str
    end_date: str
    start_utc: str
    effective_end_utc: str
    report_as_of_utc: str
    is_partial_current_period: bool
    granularity: str
    semantics_note: str = (
        "All amounts are integer paise. Reversals are attributed to the period in which "
        "the reversal entry was recorded. Archived customers with balances are included."
    )


class OverviewMetricsOut(BaseModel):
    current_outstanding_paise: int
    opening_balance_paise: int
    closing_balance_paise: int
    gross_credit_paise: int
    gross_repayments_paise: int
    credit_reversals_paise: int
    payment_reversals_paise: int
    net_credit_paise: int
    net_repayments_paise: int
    net_balance_movement_paise: int
    transaction_count: int
    active_customers_count: int
    customers_with_outstanding_count: int
    settled_customers_count: int
    archived_with_outstanding_count: int
    collection_to_credit_ratio_pct: Optional[str] = None
    collection_ratio_note: str = (
        "Gross repayments divided by gross credit during the period (may exceed 100%; null if gross credit is 0)."
    )


class ComparisonMetricOut(BaseModel):
    metric: str
    current_paise: int
    previous_paise: int
    diff_paise: int
    pct_change: Optional[str] = None
    pct_unavailable_reason: Optional[str] = None


class ReportsComparisonOut(BaseModel):
    metadata: ReportMetadataOut
    previous_start_date: str
    previous_end_date: str
    unequal_duration: bool
    comparison_note: str
    metrics: list[ComparisonMetricOut]


class ReportsOverviewOut(BaseModel):
    metadata: ReportMetadataOut
    metrics: OverviewMetricsOut
    comparison: ReportsComparisonOut


class TrendBucketOut(BaseModel):
    bucket_key: str
    label: str
    start_date: str
    end_date: str
    gross_credit_paise: int
    gross_repayments_paise: int
    credit_reversals_paise: int
    payment_reversals_paise: int
    net_credit_paise: int
    net_repayments_paise: int
    net_movement_paise: int
    closing_balance_paise: int
    transaction_count: int


class ReportsTrendsOut(BaseModel):
    metadata: ReportMetadataOut
    buckets: list[TrendBucketOut]


class CustomerReportItemOut(BaseModel):
    customer_id: int
    customer_name: str
    masked_phone: str
    is_archived: bool
    existed_in_period: bool = True
    opening_balance_paise: int
    gross_credit_paise: int
    gross_repayments_paise: int
    credit_reversals_paise: int
    payment_reversals_paise: int
    net_movement_paise: int
    closing_balance_paise: int
    current_outstanding_paise: int
    period_tx_count: int
    total_credit_count: int
    total_payment_count: int
    total_reversal_count: int
    last_transaction_at: Optional[str] = None
    last_repayment_at: Optional[str] = None
    days_since_last_transaction: Optional[int] = None
    days_since_last_repayment: Optional[int] = None
    activity_bucket: str


class ReportsCustomersOut(BaseModel):
    metadata: ReportMetadataOut
    total_count: int
    limit: int
    offset: int
    items: list[CustomerReportItemOut]


class CustomerRankingItemOut(BaseModel):
    rank: int
    is_tied: bool
    customer_id: int
    customer_name: str
    is_archived: bool
    value_paise: int
    metric_value: int = 0
    metric_unit: str = "PAISE"
    tx_count: int
    last_transaction_at: Optional[str] = None


class CustomerRankingsOut(BaseModel):
    highest_outstanding: list[CustomerRankingItemOut]
    highest_gross_credit: list[CustomerRankingItemOut]
    highest_gross_repayments: list[CustomerRankingItemOut]
    most_active: list[CustomerRankingItemOut]


class BalanceBandOut(BaseModel):
    band_key: str
    label: str
    customer_count: int
    total_outstanding_paise: int
    pct_of_customers: str
    pct_of_positive_outstanding: Optional[str] = None


class ReportsBalanceDistributionOut(BaseModel):
    metadata: ReportMetadataOut
    total_customers: int
    total_positive_outstanding_paise: int
    bands: list[BalanceBandOut]
    rankings: CustomerRankingsOut


class TransactionReportItemOut(BaseModel):
    tx_id: int
    client_tx_id: str
    customer_id: int
    customer_name: str
    tx_type: str
    amount_paise: int
    signed_effect_paise: int
    reverses_tx_id: Optional[int] = None
    reverses_tx_type: Optional[str] = None
    source: str
    note: str
    created_by_user_id: Optional[int] = None
    created_at: str


class ReportsTransactionsOut(BaseModel):
    metadata: ReportMetadataOut
    total_count: int
    limit: int
    offset: int
    items: list[TransactionReportItemOut]


class ReminderChannelNamespaceBreakdownOut(BaseModel):
    channel: str
    delivery_namespace: str
    logical_reminders_count: int
    attempts_count: int
    pending_count: int
    simulated_count: int
    test_completed_count: int
    skipped_count: int
    cancelled_count: int
    retry_pending_count: int
    failed_permanent_count: int
    delivery_unknown_count: int
    provider_accepted_count: int
    delivered_count: int


class ReportsRemindersOut(BaseModel):
    metadata: ReportMetadataOut
    time_filter_basis: str = "created_at"
    live_enabled: bool = False
    total_logical_reminders: int
    total_attempts: int
    breakdowns: list[ReminderChannelNamespaceBreakdownOut]
