import { useState } from 'react';
import { ArrowRight, Loader2, Smartphone } from 'lucide-react';
import { authApi, AuthApiError, validateIndianMobileInput } from '../../services/authApi';
import type { OtpRequestOut } from '../../types/auth';

interface LoginViewProps {
  onOtpSent: (phone: string, result: OtpRequestOut) => void;
  onSwitchToRegister: () => void;
  onSwitchToJoin?: () => void;
}

export function LoginView({ onOtpSent, onSwitchToRegister, onSwitchToJoin }: LoginViewProps) {
  const [phoneInput, setPhoneInput] = useState('');
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setFieldError(null);
    setApiError(null);

    const check = validateIndianMobileInput(phoneInput);
    if (!check.valid) {
      setFieldError(check.error);
      return;
    }

    setSubmitting(true);
    try {
      const res = await authApi.requestLoginOtp(check.normalized);
      onOtpSent(check.normalized, res);
    } catch (err) {
      setApiError(err instanceof AuthApiError ? err.detail : 'Unable to request OTP. Please retry.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <h2 className="text-2xl font-extrabold text-stone-900">Sign in to your khata</h2>
      <p className="mt-1.5 text-sm text-stone-600">
        Enter your registered Indian mobile number to receive a 6-digit OTP.
      </p>

      <form onSubmit={handleSubmit} className="mt-6 space-y-4" noValidate>
        <div>
          <label htmlFor="login-phone" className="block text-xs font-bold uppercase tracking-wider text-stone-700">
            Mobile Number
          </label>
          <div className="mt-1.5 flex items-center rounded-xl border border-stone-300 bg-stone-50 focus-within:border-emerald-700 focus-within:bg-white focus-within:ring-2 focus-within:ring-emerald-200">
            <span className="flex items-center gap-1 border-r border-stone-300 px-3 text-sm font-bold text-stone-700">
              <Smartphone className="h-4 w-4 text-emerald-700" />
              <span>+91</span>
            </span>
            <input
              id="login-phone"
              type="tel"
              inputMode="numeric"
              autoComplete="tel"
              placeholder="98765 43210"
              value={phoneInput}
              onChange={(e) => setPhoneInput(e.target.value)}
              className="min-h-[48px] w-full bg-transparent px-3 text-base font-semibold text-stone-900 outline-none"
            />
          </div>
          {fieldError && (
            <p role="alert" className="mt-1.5 text-xs font-semibold text-red-700">
              {fieldError}
            </p>
          )}
        </div>

        {apiError && (
          <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-semibold text-red-800">
            {apiError}
          </div>
        )}

        <button
          type="submit"
          disabled={submitting}
          className="flex min-h-[50px] w-full items-center justify-center gap-2 rounded-xl bg-emerald-800 px-4 text-sm font-bold text-white shadow-sm transition hover:bg-emerald-900 focus:outline-none focus:ring-4 focus:ring-emerald-200 disabled:opacity-60"
        >
          {submitting ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Sending OTP...</span>
            </>
          ) : (
            <>
              <span>Get Verification OTP</span>
              <ArrowRight className="h-4 w-4" />
            </>
          )}
        </button>
      </form>

      <div className="mt-6 space-y-2 border-t border-stone-200 pt-5 text-center text-sm text-stone-600">
        <div>
          New to VoiceKhata?{' '}
          <button
            type="button"
            onClick={onSwitchToRegister}
            className="font-bold text-emerald-800 underline-offset-2 hover:underline"
          >
            Register your shop
          </button>
        </div>
        {onSwitchToJoin && (
          <div>
            Invited as an employee?{' '}
            <button
              type="button"
              onClick={onSwitchToJoin}
              className="font-bold text-emerald-800 underline-offset-2 hover:underline"
            >
              Join a shop
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
