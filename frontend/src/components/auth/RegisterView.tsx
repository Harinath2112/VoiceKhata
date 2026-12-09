import { useState } from 'react';
import { ArrowRight, MapPin, Smartphone, Store } from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import { authApi, AuthApiError, validateIndianMobileInput } from '../../services/authApi';
import { R3_LANGUAGE_OPTIONS, type OtpRequestOut, type R3Language } from '../../types/auth';
import { Button } from '../ui/Button';
import { InlineBanner } from '../ui/FeedbackStates';

interface RegisterViewProps {
  onOtpSent: (
    phone: string,
    result: OtpRequestOut,
    payload: {
      shop_name: string;
      location: string;
      phone: string;
      preferred_language: R3Language;
      terms_accepted: boolean;
    },
  ) => void;
  onSwitchToLogin: () => void;
}

export function RegisterView({ onOtpSent, onSwitchToLogin }: RegisterViewProps) {
  const { t, mapError, locale } = useTranslation();
  const [shopName, setShopName] = useState('');
  const [location, setLocation] = useState('');
  const [phoneInput, setPhoneInput] = useState('');
  const [preferredLanguage, setPreferredLanguage] = useState<R3Language>(locale);
  const [termsAccepted, setTermsAccepted] = useState(false);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setFieldError(null);
    setApiError(null);

    if (shopName.trim().length < 2) {
      setFieldError('Enter your shop name (at least 2 characters).');
      return;
    }
    if (location.trim().length < 2) {
      setFieldError('Enter your shop area or city (at least 2 characters).');
      return;
    }
    const phoneCheck = validateIndianMobileInput(phoneInput);
    if (!phoneCheck.valid) {
      setFieldError(phoneCheck.error);
      return;
    }
    if (!termsAccepted) {
      setFieldError('Please acknowledge the draft Terms & Privacy notice before continuing.');
      return;
    }

    const reqPayload = {
      shop_name: shopName.trim(),
      location: location.trim(),
      phone: phoneCheck.normalized,
      preferred_language: preferredLanguage,
      terms_accepted: true,
    };
    setSubmitting(true);
    try {
      const res = await authApi.requestRegistrationOtp(reqPayload);
      onOtpSent(phoneCheck.normalized, res, reqPayload);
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
        <Store className="h-3.5 w-3.5" />
        {t('auth.registerBadge')}
      </div>
      <h2 className="mt-3 text-2xl font-semibold tracking-tight text-[#0F172A]">
        {t('auth.registerTitle')}
      </h2>
      <p className="mt-1 text-sm text-[#475569]">
        {t('auth.registerSubtitle')}
      </p>

      <form onSubmit={handleSubmit} className="mt-5 space-y-3.5" noValidate>
        <div>
          <label htmlFor="reg-shop-name" className="block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            {t('auth.shopNameLabel')}
          </label>
          <div className="mt-1 flex items-center rounded-xl border border-slate-300 bg-[#F8FAF9] focus-within:border-[#059669] focus-within:bg-white focus-within:ring-2 focus-within:ring-[#D1FAE5]">
            <Store className="ml-3 h-4 w-4 text-[#059669]" />
            <input
              id="reg-shop-name"
              type="text"
              placeholder={t('auth.shopNamePlaceholder')}
              value={shopName}
              onChange={(e) => setShopName(e.target.value)}
              className="min-h-[46px] w-full bg-transparent px-3 text-sm font-semibold text-[#0F172A] outline-none"
            />
          </div>
        </div>

        <div>
          <label htmlFor="reg-location" className="block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            {t('auth.locationLabel')}
          </label>
          <div className="mt-1 flex items-center rounded-xl border border-slate-300 bg-[#F8FAF9] focus-within:border-[#059669] focus-within:bg-white focus-within:ring-2 focus-within:ring-[#D1FAE5]">
            <MapPin className="ml-3 h-4 w-4 text-[#059669]" />
            <input
              id="reg-location"
              type="text"
              placeholder={t('auth.locationPlaceholder')}
              value={location}
              onChange={(e) => setLocation(e.target.value)}
              className="min-h-[46px] w-full bg-transparent px-3 text-sm font-semibold text-[#0F172A] outline-none"
            />
          </div>
        </div>

        <div>
          <label htmlFor="reg-phone" className="block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            {t('auth.phoneLabel')}
          </label>
          <div className="mt-1 flex items-center rounded-xl border border-slate-300 bg-[#F8FAF9] focus-within:border-[#059669] focus-within:bg-white focus-within:ring-2 focus-within:ring-[#D1FAE5]">
            <span className="flex items-center gap-1 border-r border-slate-300 px-3 text-sm font-bold text-[#0F172A]">
              <Smartphone className="h-4 w-4 text-[#059669]" />
              <span>+91</span>
            </span>
            <input
              id="reg-phone"
              type="tel"
              inputMode="numeric"
              autoComplete="tel"
              placeholder={t('auth.phonePlaceholder')}
              value={phoneInput}
              onChange={(e) => setPhoneInput(e.target.value)}
              className="min-h-[46px] w-full bg-transparent px-3 text-sm font-semibold text-[#0F172A] outline-none"
            />
          </div>
        </div>

        <div>
          <label htmlFor="reg-lang" className="block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            {t('auth.shopDefaultLangLabel')}
          </label>
          <select
            id="reg-lang"
            value={preferredLanguage}
            onChange={(e) => setPreferredLanguage(e.target.value as R3Language)}
            className="mt-1 min-h-[46px] w-full rounded-xl border border-slate-300 bg-[#F8FAF9] px-3 text-sm font-semibold text-[#0F172A] focus:border-[#059669] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#D1FAE5]"
          >
            {R3_LANGUAGE_OPTIONS.map((opt) => (
              <option key={opt.code} value={opt.code}>
                {opt.nativeLabel} — {opt.label}
              </option>
            ))}
          </select>
        </div>

        <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-slate-200 bg-[#F8FAF9] p-3 text-xs text-[#0F172A]">
          <input
            type="checkbox"
            checked={termsAccepted}
            onChange={(e) => setTermsAccepted(e.target.checked)}
            className="mt-0.5 h-4 w-4 rounded border-slate-300 text-[#064E3B] focus:ring-[#059669]"
          />
          <span>{t('auth.termsLabel')}</span>
        </label>

        {fieldError && (
          <p role="alert" className="text-xs font-semibold text-red-700">
            {fieldError}
          </p>
        )}

        {apiError && <InlineBanner tone="error" message={apiError} />}

        <Button type="submit" size="lg" loading={submitting} className="w-full">
          <span>{submitting ? t('auth.registerSubmitting') : t('auth.registerSubmit')}</span>
          {!submitting && <ArrowRight className="h-4 w-4" />}
        </Button>
      </form>

      <div className="mt-5 border-t border-slate-200 pt-4 text-center text-sm text-[#475569]">
        {t('auth.alreadyRegistered')}{' '}
        <button
          type="button"
          onClick={onSwitchToLogin}
          className="font-bold text-[#064E3B] underline-offset-2 hover:underline"
        >
          {t('auth.signIn')}
        </button>
      </div>
    </div>
  );
}
