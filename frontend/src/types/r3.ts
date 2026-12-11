export type R3Tab = 'dashboard' | 'voice' | 'customers' | 'reports' | 'reminders' | 'team' | 'settings';

export function getVisibleR3Tabs(role: string): R3Tab[] {
  if (role === 'OWNER') {
    return ['dashboard', 'voice', 'customers', 'reports', 'reminders', 'team', 'settings'];
  }
  return ['dashboard', 'voice', 'customers', 'settings'];
}

export type R3SupportedLang = 'en-IN' | 'hi-IN' | 'te-IN' | 'kn-IN' | 'ta-IN';
export type R3TxKind = 'CREDIT' | 'PAYMENT';
export type R3ChannelKind = 'WHATSAPP' | 'SMS';

export interface R3Customer {
  id: number;
  shop_id: number;
  name: string;
  normalized_name: string;
  phone: string;
  address: string;
  preferred_language: R3SupportedLang | string;
  balance_paise: number;
  balance_display: string;
  whatsapp_opted_in: boolean;
  sms_opted_in: boolean;
  messaging_eligible?: boolean;
  is_archived: boolean;
  last_tx_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface R3DuplicateWarning {
  customer_id: number;
  name: string;
  phone: string;
  balance_paise: number;
  balance_display: string;
  is_archived: boolean;
  match_reason: 'EXACT_PHONE' | 'EXACT_NAME' | 'SIMILAR_NAME';
}

export interface R3CustomerDirectorySummary {
  total_active_customers: number;
  total_archived_customers: number;
  outstanding_customers_count: number;
  settled_customers_count: number;
  total_outstanding_paise: number;
  total_outstanding_display: string;
  archived_outstanding_paise: number;
  archived_outstanding_display: string;
}

export interface R3CustomerDirectory {
  items: R3Customer[];
  total_count: number;
  page: number;
  page_size: number;
  total_pages: number;
  summary: R3CustomerDirectorySummary;
}

export interface R3CustomerFinancialSummary {
  total_credit_paise: number;
  total_credit_display: string;
  total_payment_paise: number;
  total_payment_display: string;
  current_balance_paise: number;
  current_balance_display: string;
  transaction_count: number;
  last_credit_at: string | null;
  last_payment_at: string | null;
  last_tx_at: string | null;
}

export interface R3Transaction {
  id: number;
  shop_id: number;
  customer_id: number;
  customer_name: string;
  tx_type: string;
  amount_paise: number;
  amount_display: string;
  note: string;
  source: string;
  raw_transcript: string;
  client_tx_id: string | null;
  reverses_tx_id: number | null;
  created_by_user_id: number | null;
  created_by_name?: string;
  running_balance_paise?: number | null;
  running_balance_display?: string;
  is_reversed?: boolean;
  reversed_by_tx_id?: number | null;
  created_at: string;
  duplicate_prevented: boolean;
}

export interface R3ReversalPreview {
  shop_id: number;
  customer_id: number;
  customer_name: string;
  original_tx_id: number;
  original_tx_type: R3TxKind;
  amount_paise: number;
  amount_display: string;
  current_balance_paise: number;
  projected_balance_paise: number;
  projected_balance_display: string;
  reason: string;
  client_tx_id: string;
  confirmation_token: string;
  expires_in_seconds: number;
}

export interface R3TransactionDetail {
  transaction: R3Transaction;
  previous_balance_paise: number | null;
  previous_balance_display: string;
  balance_after_paise: number | null;
  balance_after_display: string;
  original_tx_id: number | null;
  reversed_by_tx_id: number | null;
  is_reversed: boolean;
  reversal_reason: string;
  receipt_reference: string;
  receipt_disclaimer: string;
}

export interface R3CustomerDetail {
  customer: R3Customer;
  transactions: R3Transaction[];
  financial_summary?: R3CustomerFinancialSummary | null;
  total_transactions?: number;
  page?: number;
  page_size?: number;
  total_pages?: number;
  duplicate_warnings?: R3DuplicateWarning[];
}

export interface R3DashboardSummary {
  shop_id: number;
  shop_name: string;
  shop_location: string;
  default_language: string;
  timezone: string;
  role: string;
  shop_context_version: number;
  total_outstanding_paise: number;
  total_outstanding_display: string;
  total_credit_today_paise: number;
  total_credit_today_display: string;
  total_payments_today_paise: number;
  total_payments_today_display: string;
  customers_count: number;
  customers_with_dues_count: number;
  transactions_today_count: number;
  top_dues: R3Customer[];
  recent_transactions: R3Transaction[];
}

export interface R3TransactionPreview {
  shop_id: number;
  customer_id: number;
  customer_name: string;
  tx_type: R3TxKind;
  amount_paise: number;
  amount_display: string;
  current_balance_paise: number;
  projected_balance_paise: number;
  projected_balance_display: string;
  client_tx_id: string;
  confirmation_token: string;
  expires_in_seconds: number;
  warning: string | null;
}

export interface R3QueryComparisonSummary {
  metric_key: string;
  metric_label: string;
  first_period_label: string;
  first_start_date: string;
  first_end_date: string;
  first_amount_paise: number;
  first_amount_display: string;
  second_period_label: string;
  second_start_date: string;
  second_end_date: string;
  second_amount_paise: number;
  second_amount_display: string;
  difference_paise: number;
  difference_display: string;
  direction: 'higher' | 'lower' | 'equal';
  percentage_change_display: string | null;
  unequal_lengths: boolean;
  comparison_note: string | null;
}

export interface R3ConversationContextSummary {
  active_customer_id: number | null;
  active_customer_name: string | null;
  last_intent: string | null;
  last_metric: string | null;
  last_period: string | null;
  expires_at: number | null;
}

export interface R3VoiceParseResult {
  shop_id: number;
  shop_context_version: number;
  intent: string;
  confidence: number;
  language_detected: string;
  transcript: string;
  parsed: {
    customer_query?: string | null;
    matched_customer_id?: number | null;
    matched_customer_name?: string | null;
    amount_paise?: number | null;
    amount_rupees?: string | null;
    note?: string;
    customer_name?: string | null;
    new_customer_name?: string | null;
    new_customer_phone?: string | null;
    ambiguous_candidates?: Array<{
      id: number;
      name: string;
      phone: string;
      balance_display: string;
    }>;
  };
  assistant_reply: string;
  spoken_reply: string;
  can_commit: boolean;
  confirmation_prompt: string | null;
  confirmation_token: string | null;
  disambiguation_token?: string | null;
  client_tx_id: string | null;
  current_balance_paise: number | null;
  projected_balance_paise: number | null;
  history_transactions: R3Transaction[];
  query_result?: R3StructuredQueryResult | null;
  context_token?: string | null;
  conversation_context?: R3ConversationContextSummary | null;
  context_expired?: boolean;
  context_invalidated?: boolean;
  used_context?: boolean;
}

export interface R3QueryCustomerItem {
  customer_id: number;
  name: string;
  phone: string;
  balance_paise: number;
  balance_display: string;
  is_archived: boolean;
  last_tx_at: string | null;
  last_payment_at: string | null;
  note: string;
}

export interface R3QueryDateRangeSummary {
  period_label: string;
  start_date: string;
  end_date: string;
  timezone: string;
  gross_credit_paise: number;
  gross_credit_display: string;
  gross_payment_paise: number;
  gross_payment_display: string;
  net_credit_paise: number;
  net_credit_display: string;
  net_payment_paise: number;
  net_payment_display: string;
  tx_count: number;
}

export interface R3StructuredQueryResult {
  query_intent: string;
  result_kind:
    | 'amount'
    | 'count'
    | 'ranking'
    | 'customers'
    | 'transactions'
    | 'date_summary'
    | 'comparison'
    | 'customer_detail'
    | 'guidance'
    | 'clarification'
    | 'empty'
    | 'unsupported';
  headline: string;
  text_reply: string;
  spoken_reply: string;
  amount_paise: number | null;
  amount_display: string | null;
  count_value: number | null;
  total_matches: number;
  displayed_count: number;
  date_range_label: string | null;
  applied_filters: Record<string, string>;
  customer_ids: number[];
  customers: R3QueryCustomerItem[];
  transactions: R3Transaction[];
  date_summary: R3QueryDateRangeSummary | null;
  comparison?: R3QueryComparisonSummary | null;
  guidance_steps: string[];
  used_context?: boolean;
  has_tie?: boolean;
  suggested_followups?: string[];
}

export interface R3ReminderSettings {
  shop_id: number;
  auto_reminders_enabled: boolean;
  reminder_time_local: string;
  timezone: string;
  reminder_sms_enabled: boolean;
  reminder_whatsapp_enabled: boolean;
  reminder_mode?: 'MANUAL_SMS' | 'SIMULATION';
  next_scheduled_period: string;
  next_scheduled_at_utc: string;
  simulation_mode: boolean;
  catchup_hours: number;
}

export interface R3ReminderMonthlySummary {
  billing_period: string;
  eligible_customers_count: number;
  eligible_sms_jobs_count: number;
  eligible_whatsapp_jobs_count: number;
  total_eligible_outstanding_paise: number;
  total_eligible_outstanding_display: string;
  simulated_count: number;
  pending_count: number;
  retry_pending_count: number;
  failed_count: number;
  skipped_or_cancelled_count: number;
  is_simulated: boolean;
}

export interface R3ManualSmsItem {
  log_id: number | null;
  customer_id: number;
  customer_name: string;
  masked_phone: string;
  billing_period: string;
  channel: string;
  delivery_namespace: string;
  status: string;
  eligible: boolean;
  eligibility_reason: string;
  current_balance_paise: number;
  current_balance_display: string;
  planned_amount_paise: number | null;
  reported_amount_paise?: number | null;
  reported_amount_display?: string | null;
  message_text: string;
  message_language: string;
  consent_revision: number | null;
  prepared_at: string | null;
  handoff_requested_at: string | null;
  user_reported_sent_at: string | null;
  status_reason: string | null;
  is_stale: boolean;
  stale_reason: string | null;
  sms_uri: string | null;
  updated_at: string;
}

export interface R3ManualSmsList {
  shop_id: number;
  billing_period: string;
  reminder_mode: string;
  due_count: number;
  prepared_count: number;
  handoff_requested_count: number;
  user_reported_sent_count: number;
  skipped_count: number;
  cancelled_count: number;
  ineligible_count: number;
  expired_count: number;
  eligible_count: number;
  total_eligible_amount_paise: number;
  total_eligible_amount_display: string;
  items: R3ManualSmsItem[];
}

export interface R3ManualSmsCatchupResult {
  billing_period: string;
  created_due_count: number;
  expired_count: number;
  marked_ineligible_count: number;
  auto_reminders_enabled: boolean;
}

export interface R3ReminderPreviewItem {
  customer_id: number;
  customer_name: string;
  phone: string;
  masked_phone?: string;
  preferred_language: string;
  balance_paise: number;
  balance_display: string;
  whatsapp_opted_in: boolean;
  sms_opted_in: boolean;
  eligible_whatsapp: boolean;
  eligible_sms: boolean;
  whatsapp_reason?: string;
  sms_reason?: string;
  message_text: string;
  sms_message_text?: string;
}

export interface R3ReminderDispatchResult {
  job_id: number;
  shop_id: number;
  billing_period: string;
  channel: R3ChannelKind;
  total_targeted: number;
  sent_count: number;
  skipped_count: number;
  is_simulated: boolean;
  simulation_notice: string;
  items: Array<{
    customer_id: number;
    customer_name: string;
    balance_display: string;
    channel: string;
    status: string;
    message_text: string;
  }>;
}

export interface R3ReminderLog {
  id: number;
  job_id: number;
  shop_id: number;
  customer_id: number;
  customer_name: string;
  masked_phone?: string;
  billing_period: string;
  channel: string;
  delivery_namespace?: string;
  processing_origin?: string;
  consent_revision?: number;
  status: string;
  attempt_count?: number;
  next_retry_at?: string | null;
  last_attempt_at?: string | null;
  completed_at?: string | null;
  error_message?: string | null;
  eligibility_reason?: string | null;
  planned_amount_paise?: number | null;
  processed_amount_paise?: number | null;
  message_language?: string;
  template_version?: string;
  provider_name?: string | null;
  provider_message_id?: string | null;
  outcome_code?: string | null;
  is_simulated: boolean;
  message_text: string;
  created_at: string;
}

export interface R3ProviderReadiness {
  execution_mode: string;
  live_enabled: boolean;
  simulation: {
    provider: string;
    ready: boolean;
    mode: string;
  };
  whatsapp: {
    provider: string;
    configured: boolean;
    live_ready: boolean;
    webhook_secret_configured: boolean;
    sender_ref: string;
    missing_env_vars: string[];
  };
  sms: {
    provider: string;
    configured: boolean;
    live_ready: boolean;
    dlt_configured: boolean;
    webhook_secret_configured: boolean;
    sender_ref: string;
    missing_env_vars: string[];
  };
  limits: {
    daily_shop_cap: number;
    monthly_shop_cap: number;
    monthly_budget_paise: number;
    per_minute_rate_limit: number;
  };
}

export interface R3ShopSettings {
  shop_id: number;
  name: string;
  location: string;
  default_language: string;
  timezone: string;
  status: string;
  role: string;
}

export interface R3TeamMember {
  membership_id: number;
  user_id: number;
  display_name: string;
  masked_phone: string;
  role: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface R3Invitation {
  id: number;
  shop_id: number;
  shop_name: string;
  employee_name: string;
  masked_phone: string;
  intended_role: string;
  status: string;
  expires_at: string;
  created_at: string;
  invitation_secret?: string | null;
}

export interface R3UserInvitation {
  id: number;
  shop_id: number;
  shop_name: string;
  shop_location: string;
  employee_name: string;
  intended_role: string;
  status: string;
  expires_at: string;
  created_at: string;
  invitation_secret?: string | null;
}

export interface R3TeamActivity {
  id: number;
  action: string;
  entity_type: string;
  entity_id: string;
  actor_name: string;
  metadata_json: string;
  created_at: string;
}

export interface R3TeamOverview {
  shop_id: number;
  shop_name: string;
  total_members: number;
  active_members: number;
  pending_invitations: number;
  members: R3TeamMember[];
  invitations: R3Invitation[];
}

export interface R3AcceptInvitationResult {
  accepted: boolean;
  shop_id: number;
  shop_name: string;
  role: string;
  membership_id: number;
}

export type R3ReportPreset =
  | 'today'
  | 'yesterday'
  | 'this_week'
  | 'last_week'
  | 'this_month'
  | 'last_month'
  | 'this_year'
  | 'last_year'
  | 'custom';

export type R3ReportGranularity = 'daily' | 'weekly' | 'monthly';

export type R3ReportExportType =
  | 'overview'
  | 'balances'
  | 'customer_activity'
  | 'transactions'
  | 'trends'
  | 'reminders';

export interface R3ReportMetadata {
  report_type: string;
  shop_id: number;
  shop_name: string;
  currency: string;
  timezone: string;
  preset: string;
  start_date: string;
  end_date: string;
  start_utc: string;
  effective_end_utc: string;
  report_as_of_utc: string;
  is_partial_current_period: boolean;
  granularity: string;
  semantics_note: string;
}

export interface R3OverviewMetrics {
  current_outstanding_paise: number;
  opening_balance_paise: number;
  closing_balance_paise: number;
  gross_credit_paise: number;
  gross_repayments_paise: number;
  credit_reversals_paise: number;
  payment_reversals_paise: number;
  net_credit_paise: number;
  net_repayments_paise: number;
  net_balance_movement_paise: number;
  transaction_count: number;
  active_customers_count: number;
  customers_with_outstanding_count: number;
  settled_customers_count: number;
  archived_with_outstanding_count: number;
  collection_to_credit_ratio_pct: string | null;
  collection_ratio_note: string;
}

export interface R3ComparisonMetric {
  metric: string;
  current_paise: number;
  previous_paise: number;
  diff_paise: number;
  pct_change: string | null;
  pct_unavailable_reason: string | null;
}

export interface R3ReportsComparison {
  metadata: R3ReportMetadata;
  previous_start_date: string;
  previous_end_date: string;
  unequal_duration: boolean;
  comparison_note: string;
  metrics: R3ComparisonMetric[];
}

export interface R3ReportsOverview {
  metadata: R3ReportMetadata;
  metrics: R3OverviewMetrics;
  comparison: R3ReportsComparison;
}

export interface R3TrendBucket {
  bucket_key: string;
  label: string;
  start_date: string;
  end_date: string;
  gross_credit_paise: number;
  gross_repayments_paise: number;
  credit_reversals_paise: number;
  payment_reversals_paise: number;
  net_credit_paise: number;
  net_repayments_paise: number;
  net_movement_paise: number;
  closing_balance_paise: number;
  transaction_count: number;
}

export interface R3ReportsTrends {
  metadata: R3ReportMetadata;
  buckets: R3TrendBucket[];
}

export interface R3CustomerReportItem {
  customer_id: number;
  customer_name: string;
  masked_phone: string;
  is_archived: boolean;
  opening_balance_paise: number;
  gross_credit_paise: number;
  gross_repayments_paise: number;
  credit_reversals_paise: number;
  payment_reversals_paise: number;
  net_movement_paise: number;
  closing_balance_paise: number;
  current_outstanding_paise: number;
  period_tx_count: number;
  total_credit_count: number;
  total_payment_count: number;
  total_reversal_count: number;
  last_transaction_at: string | null;
  last_repayment_at: string | null;
  days_since_last_transaction: number | null;
  days_since_last_repayment: number | null;
  activity_bucket: string;
  existed_in_period?: boolean;
}

export interface R3ReportsCustomers {
  metadata: R3ReportMetadata;
  total_count: number;
  limit: number;
  offset: number;
  items: R3CustomerReportItem[];
}

export interface R3BalanceBand {
  band_key: string;
  label: string;
  customer_count: number;
  total_outstanding_paise: number;
  pct_of_customers: string;
  pct_of_positive_outstanding: string | null;
}

export interface R3CustomerRankingItem {
  rank: number;
  is_tied: boolean;
  customer_id: number;
  customer_name: string;
  is_archived: boolean;
  value_paise: number;
  metric_value?: number;
  metric_unit?: string;
  tx_count: number;
  last_transaction_at: string | null;
}

export interface R3ReportsBalanceDistribution {
  metadata: R3ReportMetadata;
  total_customers: number;
  total_positive_outstanding_paise: number;
  bands: R3BalanceBand[];
  rankings: {
    highest_outstanding: R3CustomerRankingItem[];
    highest_gross_credit: R3CustomerRankingItem[];
    highest_gross_repayments: R3CustomerRankingItem[];
    most_active: R3CustomerRankingItem[];
  };
}

export interface R3TransactionReportItem {
  tx_id: number;
  client_tx_id: string;
  customer_id: number;
  customer_name: string;
  tx_type: string;
  amount_paise: number;
  signed_effect_paise: number;
  reverses_tx_id: number | null;
  reverses_tx_type: string | null;
  source: string;
  note: string;
  created_by_user_id: number | null;
  created_at: string;
}

export interface R3ReportsTransactions {
  metadata: R3ReportMetadata;
  total_count: number;
  limit: number;
  offset: number;
  items: R3TransactionReportItem[];
}

export interface R3ReminderBreakdown {
  channel: string;
  delivery_namespace: string;
  logical_reminders_count: number;
  attempts_count: number;
  pending_count: number;
  simulated_count: number;
  test_completed_count: number;
  skipped_count: number;
  cancelled_count: number;
  retry_pending_count: number;
  failed_permanent_count: number;
  delivery_unknown_count: number;
  provider_accepted_count: number;
  delivered_count: number;
}

export interface R3ReportsReminders {
  metadata: R3ReportMetadata;
  time_filter_basis: string;
  live_enabled: boolean;
  total_logical_reminders: number;
  total_attempts: number;
  breakdowns: R3ReminderBreakdown[];
}
