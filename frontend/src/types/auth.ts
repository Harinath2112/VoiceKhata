export type R3Language = 'en-IN' | 'hi-IN' | 'te-IN' | 'kn-IN' | 'ta-IN';

export const R3_LANGUAGE_OPTIONS: ReadonlyArray<{
  code: R3Language;
  label: string;
  nativeLabel: string;
}> = [
  { code: 'en-IN', label: 'English', nativeLabel: 'English' },
  { code: 'hi-IN', label: 'Hindi', nativeLabel: 'हिन्दी' },
  { code: 'te-IN', label: 'Telugu', nativeLabel: 'తెలుగు' },
  { code: 'kn-IN', label: 'Kannada', nativeLabel: 'ಕನ್ನಡ' },
  { code: 'ta-IN', label: 'Tamil', nativeLabel: 'தமிழ்' },
];

export interface UserOut {
  id: number;
  phone: string;
  masked_phone: string;
  display_name: string;
  preferred_language: string;
  is_verified: boolean;
  phone_verified?: boolean;
  has_password?: boolean;
  status: string;
}

export interface AuthCapabilitiesOut {
  auth_mode: string;
  restricted_registration: boolean;
  password_enabled: boolean;
  otp_enabled: boolean;
}

export interface RecoveryCodesOut {
  codes: string[];
  message: string;
}

export interface StatusMessageOut {
  status: string;
  message: string;
}

export interface ShopSummaryOut {
  id: number;
  name: string;
  location: string;
  default_language: string;
  timezone: string;
  role: string;
  status: string;
}

export interface OtpRequestOut {
  challenge_id: number;
  masked_phone: string;
  expires_in_seconds: number;
  resend_cooldown_seconds: number;
  is_simulated: boolean;
  message: string;
  dev_otp?: string | null;
}

export interface AuthSessionOut {
  access_token: string;
  token_type: string;
  expires_in_seconds: number;
  user: UserOut;
  shops: ShopSummaryOut[];
  active_shop_id: number | null;
  shop_context_version?: number;
}

export interface EmptyShopSummaryOut {
  shop_id: number;
  shop_name: string;
  location: string;
  role: string;
  default_language: string;
  total_customers: number;
  total_transactions: number;
  total_credit_paise: number;
  total_credit_display: string;
  total_repayments_paise: number;
  total_repayments_display: string;
  total_outstanding_paise: number;
  total_outstanding_display: string;
  total_reminders: number;
}
