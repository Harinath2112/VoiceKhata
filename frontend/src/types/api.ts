export type SupportedLanguage = 'en-IN' | 'hi-IN' | 'te-IN' | 'ta-IN' | 'kn-IN';

export type TransactionType = 'CREDIT' | 'PAYMENT';

export type VoiceIntent =
  | 'CREDIT'
  | 'PAYMENT'
  | 'BALANCE_QUERY'
  | 'TRANSACTION_HISTORY'
  | 'DELETE_CUSTOMER'
  | 'CREATE_CUSTOMER'
  | 'SHOP_SUMMARY'
  | 'REMINDER_QUERY'
  | 'CANCEL'
  | 'UNKNOWN';

export type VoiceState =
  | 'Idle'
  | 'Listening'
  | 'Processing'
  | 'Confirming'
  | 'Success'
  | 'Error';

export type AppTab = 'dashboard' | 'voice' | 'customers' | 'reminders';

export interface CustomerOut {
  id: number;
  name: string;
  phone: string | null;
  preferred_language: string;
  reminder_consent: boolean;
  balance_paise: number;
  balance_rupees: string;
  balance_display: string;
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface CustomerCreate {
  name: string;
  phone?: string | null;
  preferred_language?: string;
  reminder_consent?: boolean;
  notes?: string;
}

export interface CustomerUpdate {
  name?: string;
  phone?: string | null;
  preferred_language?: string;
  reminder_consent?: boolean;
  notes?: string;
}

export interface TransactionOut {
  id: number;
  client_tx_id: string;
  customer_id: number;
  customer_name: string;
  tx_type: TransactionType;
  amount_paise: number;
  amount_rupees: string;
  amount_display: string;
  balance_after_paise: number;
  balance_after_display: string;
  note: string;
  source: string;
  raw_transcript: string | null;
  language_hint: string | null;
  created_at: string;
  duplicate_prevented: boolean;
}

export interface CustomerDetailOut {
  customer: CustomerOut;
  transactions: TransactionOut[];
  total_credit_paise: number;
  total_credit_display: string;
  total_paid_paise: number;
  total_paid_display: string;
}

export interface TransactionCreate {
  client_tx_id: string;
  customer_id?: number | null;
  customer_name?: string | null;
  customer_phone?: string | null;
  preferred_language?: string;
  tx_type: TransactionType;
  amount_rupees?: string;
  amount_paise?: number;
  note?: string;
  source: 'voice' | 'manual';
  raw_transcript?: string | null;
  language_hint?: string | null;
}

export interface CandidateCustomer {
  id: number;
  name: string;
  phone: string | null;
  preferred_language: string;
  balance_paise: number;
  balance_display: string;
  match_score: number;
  match_reason: string;
}

export interface ParsedDraft {
  intent: VoiceIntent;
  tx_type: TransactionType | null;
  customer_name: string | null;
  customer_phone: string | null;
  matched_customer_id: number | null;
  amount_paise: number | null;
  amount_rupees: string | null;
  amount_display: string | null;
  current_balance_paise: number | null;
  current_balance_display: string | null;
  projected_balance_paise: number | null;
  projected_balance_display: string | null;
  note: string;
  language_detected: string;
  is_new_customer: boolean;
}

export interface DeleteCustomerOut {
  deleted_id: number;
  deleted_name: string;
  previous_balance_paise: number;
  previous_balance_display: string;
}

export interface VoiceParseResponse {
  raw_transcript: string;
  normalized_transcript: string;
  intent: VoiceIntent;
  confidence: number;
  requires_confirmation: boolean;
  needs_disambiguation: boolean;
  can_commit: boolean;
  parsed: ParsedDraft;
  candidates: CandidateCustomer[];
  recent_transactions?: TransactionOut[];
  warnings: string[];
  tts_prompt: string;
  suggested_client_tx_id: string;
}

export interface DashboardSummary {
  shop_name: string;
  total_customers: number;
  customers_with_dues: number;
  today_transactions_count: number;
  today_credit_paise: number;
  today_credit_display: string;
  today_payments_paise: number;
  today_payments_display: string;
  total_receivable_paise: number;
  total_receivable_display: string;
  total_advance_paise: number;
  total_advance_display: string;
  total_credit_issued_paise: number;
  total_credit_issued_display: string;
  total_payments_collected_paise: number;
  total_payments_collected_display: string;
  recent_transactions: TransactionOut[];
  top_debtors: CustomerOut[];
}

export interface ShopSettingsOut {
  shop_name: string;
}

export interface ReminderPreviewRequest {
  customer_ids?: number[] | null;
  language_override?: string | null;
  channel: 'whatsapp_preview' | 'sms_preview';
  min_balance_paise?: number;
  respect_consent?: boolean;
}

export interface ReminderPreviewItem {
  customer_id: number;
  customer_name: string;
  phone: string | null;
  language: string;
  channel: string;
  balance_paise: number;
  balance_display: string;
  message_text: string;
  is_simulated: boolean;
}

export interface ReminderBatchOut {
  is_simulated: boolean;
  simulation_notice: string;
  shop_name: string;
  total_recipients: number;
  skipped_unconsented_count: number;
  total_outstanding_paise: number;
  total_outstanding_display: string;
  previews: ReminderPreviewItem[];
}

export interface ReminderLogOut {
  id: number;
  customer_id: number;
  customer_name: string;
  channel: string;
  language: string;
  balance_paise: number;
  balance_display: string;
  message_text: string;
  is_simulated: boolean;
  created_at: string;
}
