import { useState } from 'react';
import { ArrowLeft, ArrowRight, Loader2, Users } from 'lucide-react';
import { authApi, AuthApiError, validateIndianMobileInput } from '../../services/authApi';
import type { OtpRequestOut } from '../../types/auth';

interface JoinShopViewProps {
  onOtpSent: (phone: string, challenge: OtpRequestOut) => void;
  onSwitchToLogin: () => void;
}

export function JoinShopView({ onOtpSent, onSwitchToLogin }: JoinShopViewProps) {
  const [phoneInput, setPhoneInput] = useState('');
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setApiError(null);
    const check = validateIndianMobileInput(phoneInput);
    if (!check.valid || !check.normalized) {
      setFieldError(check.error);
      return;
    }
    setFieldError(null);
    setSubmitting(true);
    try {
      const challenge = await authApi.requestJoinOtp(check.normalized);
      onOtpSent(check.normalized, challenge);
    } catch (err) {
      setApiError(err instanceof AuthApiError ? err.detail : 'Unable to send join OTP.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <button
        type="button"
        onClick={onSwitchToLogin}
        className="mb-3 inline-flex items-center gap-1 text-xs font-bold text-stone-600 hover:text-stone-900"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        Back to Sign In
      </button>

      <div className="mb-6">
        <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-bold text-emerald-800">
          <Users className="h-3.5 w-3.5" />
          Employee Access
        </span>
        <h2 className="mt-3 text-2xl font-extrabold text-stone-900">Join a Shop</h2>
        <p className="mt-1 text-sm text-stone-600">
          Verify the mobile number where your shop owner sent an invitation. No separate shop
          registration needed.
        </p>
      </div>

      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <div>
          <label htmlFor="join-phone" className="mb-1.5 block text-sm font-bold text-stone-800">
            Invited Mobile Number
          </label>
          <div className="flex overflow-hidden rounded-xl border border-stone-300 bg-white focus-within:border-emerald-700 focus-within:ring-2 focus-within:ring-emerald-200">
            <span className="flex items-center border-r border-stone-200 bg-stone-50 px-3.5 text-sm font-bold text-stone-700">
              +91
            </span>
            <input
              id="join-phone"
              type="tel"
              inputMode="numeric"
              autoComplete="tel"
              placeholder="98765 43210"
              value={phoneInput}
              onChange={(e) => {
                setPhoneInput(e.target.value);
                if (fieldError) setFieldError(null);
                if (apiError) setApiError(null);
              }}
              className="min-h-[48px] w-full px-3.5 text-base text-stone-900 outline-none placeholder:text-stone-400"
            />
          </div>
          {fieldError && (
            <p role="alert" className="mt-1.5 text-xs font-semibold text-red-700">
              {fieldError}
            </p>
          )}
        </div>

        {apiError && (
          <div
            role="alert"
            className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-semibold text-red-800"
          >
            {apiError}
          </div>
        )}

        <button
          type="submit"
          disabled={submitting}
          className="flex min-h-[50px] w-full items-center justify-center gap-2 rounded-xl bg-emerald-800 px-4 text-sm font-bold text-white shadow-sm transition hover:bg-emerald-900 disabled:opacity-60"
        >
          {submitting ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Checking invitation...</span>
            </>
          ) : (
            <>
              <span>Verify Invited Number</span>
              <ArrowRight className="h-4 w-4" />
            </>
          )}
        </button>
      </form>
    </div>
  );
}
