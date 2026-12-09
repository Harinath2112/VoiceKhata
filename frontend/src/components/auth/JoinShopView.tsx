import { useState } from 'react';
import { ArrowLeft, ArrowRight, Users } from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import { authApi, AuthApiError, validateIndianMobileInput } from '../../services/authApi';
import type { OtpRequestOut } from '../../types/auth';
import { Button } from '../ui/Button';
import { InlineBanner } from '../ui/FeedbackStates';

interface JoinShopViewProps {
  onOtpSent: (phone: string, challenge: OtpRequestOut) => void;
  onSwitchToLogin: () => void;
}

export function JoinShopView({ onOtpSent, onSwitchToLogin }: JoinShopViewProps) {
  const { t, mapError } = useTranslation();
  const [phoneInput, setPhoneInput] = useState('');
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setApiError(null);
    const check = validateIndianMobileInput(phoneInput);
    if (!check.valid || !check.normalized) {
      setFieldError(t('auth.invalidPhone'));
      return;
    }
    setFieldError(null);
    setSubmitting(true);
    try {
      const challenge = await authApi.requestJoinOtp(check.normalized);
      onOtpSent(check.normalized, challenge);
    } catch (err) {
      setApiError(
        err instanceof AuthApiError ? mapError(err.status, err.detail) : mapError(undefined),
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <button
        type="button"
        onClick={onSwitchToLogin}
        className="mb-3 inline-flex items-center gap-1 text-xs font-bold text-[#475569] hover:text-[#0F172A]"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        {t('auth.backToLogin')}
      </button>

      <div className="mb-6">
        <span className="inline-flex items-center gap-1.5 rounded-full bg-[#D1FAE5] px-3 py-1 text-xs font-bold text-[#064E3B]">
          <Users className="h-3.5 w-3.5" />
          {t('auth.joinBadge')}
        </span>
        <h2 className="mt-3 text-2xl font-semibold tracking-tight text-[#0F172A]">
          {t('auth.joinTitle')}
        </h2>
        <p className="mt-1 text-sm text-[#475569]">
          {t('auth.joinSubtitle')}
        </p>
      </div>

      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <div>
          <label htmlFor="join-phone" className="mb-1.5 block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            {t('auth.phoneLabel')}
          </label>
          <div className="flex overflow-hidden rounded-xl border border-slate-300 bg-white focus-within:border-[#059669] focus-within:ring-2 focus-within:ring-[#D1FAE5]">
            <span className="flex items-center border-r border-slate-200 bg-[#F8FAF9] px-3.5 text-sm font-bold text-[#0F172A]">
              +91
            </span>
            <input
              id="join-phone"
              type="tel"
              inputMode="numeric"
              autoComplete="tel"
              placeholder={t('auth.phonePlaceholder')}
              value={phoneInput}
              onChange={(e) => {
                setPhoneInput(e.target.value);
                if (fieldError) setFieldError(null);
                if (apiError) setApiError(null);
              }}
              className="min-h-[48px] w-full px-3.5 text-base text-[#0F172A] outline-none placeholder:text-slate-400"
            />
          </div>
          {fieldError && (
            <p role="alert" className="mt-1.5 text-xs font-semibold text-red-700">
              {fieldError}
            </p>
          )}
        </div>

        {apiError && <InlineBanner tone="error" message={apiError} />}

        <Button type="submit" size="lg" loading={submitting} className="w-full">
          <span>{submitting ? t('auth.sendingOtp') : t('auth.joinSubmit')}</span>
          {!submitting && <ArrowRight className="h-4 w-4" />}
        </Button>
      </form>
    </div>
  );
}
