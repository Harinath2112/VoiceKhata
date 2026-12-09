import { useState } from 'react';
import { ArrowRight, Smartphone, Store, Users } from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import { authApi, AuthApiError, validateIndianMobileInput } from '../../services/authApi';
import type { OtpRequestOut } from '../../types/auth';
import { Button } from '../ui/Button';
import { InlineBanner } from '../ui/FeedbackStates';

interface LoginViewProps {
  onOtpSent: (phone: string, result: OtpRequestOut) => void;
  onSwitchToRegister: () => void;
  onSwitchToJoin?: () => void;
}

export function LoginView({ onOtpSent, onSwitchToRegister, onSwitchToJoin }: LoginViewProps) {
  const { t, mapError } = useTranslation();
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
      setFieldError(t('auth.invalidPhone'));
      return;
    }

    setSubmitting(true);
    try {
      const res = await authApi.requestLoginOtp(check.normalized);
      onOtpSent(check.normalized, res);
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
      <div className="inline-flex items-center gap-1.5 rounded-full bg-[#D1FAE5] px-3 py-1 text-xs font-bold text-[#064E3B]">
        <Smartphone className="h-3.5 w-3.5" />
        {t('common.appName')}
      </div>
      <h2 className="mt-3 text-2xl font-semibold tracking-tight text-[#0F172A]">
        {t('auth.loginTitle')}
      </h2>
      <p className="mt-1 text-sm text-[#475569]">
        {t('auth.loginSubtitle')}
      </p>

      <form onSubmit={handleSubmit} className="mt-6 space-y-4" noValidate>
        <div>
          <label htmlFor="login-phone" className="mb-1.5 block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            {t('auth.phoneLabel')}
          </label>
          <div className="flex overflow-hidden rounded-xl border border-slate-300 bg-white focus-within:border-[#059669] focus-within:ring-2 focus-within:ring-[#D1FAE5]">
            <span className="flex items-center border-r border-slate-200 bg-[#F8FAF9] px-3.5 text-sm font-bold text-[#0F172A]">
              +91
            </span>
            <input
              id="login-phone"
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
          <span>{submitting ? t('auth.sendingOtp') : t('auth.sendOtp')}</span>
          {!submitting && <ArrowRight className="h-4 w-4" />}
        </Button>
      </form>

      <div className="mt-6 grid grid-cols-1 gap-2.5 border-t border-slate-200 pt-5 sm:grid-cols-2">
        <button
          type="button"
          onClick={onSwitchToRegister}
          className="flex items-center gap-2.5 rounded-2xl border border-slate-200 bg-[#F8FAF9] p-3 text-left transition hover:border-[#059669] hover:bg-[#D1FAE5]/40"
        >
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#D1FAE5] text-[#064E3B]">
            <Store className="h-4 w-4" />
          </span>
          <div>
            <div className="text-xs font-semibold text-[#0F172A]">{t('auth.createShop')}</div>
            <div className="text-[11px] text-[#475569]">{t('common.owner')}</div>
          </div>
        </button>

        {onSwitchToJoin && (
          <button
            type="button"
            onClick={onSwitchToJoin}
            className="flex items-center gap-2.5 rounded-2xl border border-slate-200 bg-[#F8FAF9] p-3 text-left transition hover:border-[#059669] hover:bg-[#D1FAE5]/40"
          >
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-sky-100 text-sky-800">
              <Users className="h-4 w-4" />
            </span>
            <div>
              <div className="text-xs font-semibold text-[#0F172A]">{t('auth.joinShop')}</div>
              <div className="text-[11px] text-[#475569]">{t('common.employee')}</div>
            </div>
          </button>
        )}
      </div>
    </div>
  );
}
