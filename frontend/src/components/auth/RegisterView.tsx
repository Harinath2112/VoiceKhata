import { useState } from 'react';
import { ArrowLeft, ArrowRight, KeyRound, MapPin, Smartphone, Store } from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import {
  authApi,
  AuthApiError,
  getUnicodeCodePointLength,
  validateIndianMobileInput,
  validatePasswordInput,
} from '../../services/authApi';
import { R3_LANGUAGE_OPTIONS, type AuthSessionOut, type R3Language } from '../../types/auth';
import { Button } from '../ui/Button';
import { InlineBanner } from '../ui/FeedbackStates';
import { PasswordInput } from './PasswordInput';

interface RegisterViewProps {
  restrictedRegistration?: boolean;
  onAuthenticated: (session: AuthSessionOut) => void;
  onSwitchToLogin: () => void;
}

export function RegisterView({
  restrictedRegistration = true,
  onAuthenticated,
  onSwitchToLogin,
}: RegisterViewProps) {
  const { t, mapError, locale } = useTranslation();
  const [shopName, setShopName] = useState('');
  const [location, setLocation] = useState('');
  const [phoneInput, setPhoneInput] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [registrationCode, setRegistrationCode] = useState('');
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

    const cleanShop = shopName.trim().replace(/\s+/g, ' ');
    const cleanLoc = location.trim().replace(/\s+/g, ' ');
    if (Array.from(cleanShop).length < 2 || Array.from(cleanShop).length > 120) {
      setFieldError(t('errors.validation'));
      return;
    }
    if (Array.from(cleanLoc).length < 2 || Array.from(cleanLoc).length > 200) {
      setFieldError(t('errors.validation'));
      return;
    }
    const phoneCheck = validateIndianMobileInput(phoneInput);
    if (!phoneCheck.valid) {
      setFieldError(t('auth.invalidPhone'));
      return;
    }
    const pwCheck = validatePasswordInput(password, confirmPassword);
    if (!pwCheck.valid) {
      if (pwCheck.code === 'PASSWORD_TOO_SHORT') setFieldError(t('errors.passwordTooShort'));
      else if (pwCheck.code === 'PASSWORD_TOO_LONG') setFieldError(t('errors.passwordTooLong'));
      else setFieldError(t('errors.passwordMismatch'));
      return;
    }
    if (restrictedRegistration && registrationCode.trim().length < 8) {
      setFieldError(t('errors.invalidRegistrationCode'));
      return;
    }
    if (!termsAccepted) {
      setFieldError(t('errors.validation'));
      return;
    }

    setSubmitting(true);
    try {
      const session = await authApi.registerWithPassword({
        shop_name: cleanShop,
        location: cleanLoc,
        phone: phoneCheck.normalized,
        password,
        confirm_password: confirmPassword,
        preferred_language: preferredLanguage,
        registration_code: registrationCode.trim(),
        terms_accepted: true,
      });
      setPassword('');
      setConfirmPassword('');
      setRegistrationCode('');
      onAuthenticated(session);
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

      <div className="inline-flex items-center gap-1.5 rounded-full bg-[#D1FAE5] px-3 py-1 text-xs font-bold text-[#064E3B]">
        <Store className="h-3.5 w-3.5" />
        {t('auth.registerBadge')}
      </div>
      <h2 className="mt-3 text-2xl font-semibold tracking-tight text-[#0F172A]">
        {t('auth.registerTitle')}
      </h2>
      <p className="mt-1 text-sm text-[#475569]">{t('auth.registerSubtitle')}</p>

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
              maxLength={120}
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
              maxLength={200}
              placeholder={t('auth.locationPlaceholder')}
              value={location}
              onChange={(e) => setLocation(e.target.value)}
              className="min-h-[46px] w-full bg-transparent px-3 text-sm text-[#0F172A] outline-none"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="reg-phone" className="block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
              {t('auth.phoneLabel')}
            </label>
            <div className="mt-1 flex overflow-hidden rounded-xl border border-slate-300 bg-white focus-within:border-[#059669] focus-within:ring-2 focus-within:ring-[#D1FAE5]">
              <span className="flex items-center border-r border-slate-200 bg-[#F8FAF9] px-3 text-xs font-bold text-[#0F172A]">
                +91
              </span>
              <input
                id="reg-phone"
                type="tel"
                inputMode="numeric"
                autoComplete="username"
                placeholder={t('auth.phonePlaceholder')}
                value={phoneInput}
                onChange={(e) => setPhoneInput(e.target.value)}
                className="min-h-[46px] w-full px-3 text-sm text-[#0F172A] outline-none"
              />
            </div>
          </div>

          <div>
            <label htmlFor="reg-language" className="block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
              {t('auth.shopDefaultLangLabel')}
            </label>
            <select
              id="reg-language"
              value={preferredLanguage}
              onChange={(e) => setPreferredLanguage(e.target.value as R3Language)}
              className="mt-1 min-h-[46px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm text-[#0F172A] outline-none focus:border-[#059669] focus:ring-2 focus:ring-[#D1FAE5]"
            >
              {R3_LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.code} value={opt.code}>
                  {opt.nativeLabel} ({opt.label})
                </option>
              ))}
            </select>
          </div>
        </div>

        <PasswordInput
          id="reg-password"
          label={t('auth.passwordLabel')}
          value={password}
          onChange={setPassword}
          placeholder={t('auth.passwordPlaceholder')}
          autoComplete="new-password"
          describedBy="reg-pw-guide"
        />
        <p id="reg-pw-guide" className="text-[11px] text-[#475569]">
          {t('auth.passwordGuidance')} ({t('auth.passwordLengthCount', { count: getUnicodeCodePointLength(password) })})
        </p>

        <PasswordInput
          id="reg-confirm-password"
          label={t('auth.confirmPasswordLabel')}
          value={confirmPassword}
          onChange={setConfirmPassword}
          placeholder={t('auth.confirmPasswordPlaceholder')}
          autoComplete="new-password"
        />

        <div>
          <label htmlFor="reg-code" className="mb-1 flex items-center gap-1 text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            <KeyRound className="h-3.5 w-3.5 text-[#059669]" />
            {t('auth.registrationCodeLabel')}
          </label>
          <input
            id="reg-code"
            type="text"
            autoComplete="off"
            placeholder={t('auth.registrationCodePlaceholder')}
            value={registrationCode}
            onChange={(e) => setRegistrationCode(e.target.value)}
            className="min-h-[46px] w-full rounded-xl border border-slate-300 bg-white px-3.5 text-sm text-[#0F172A] outline-none focus:border-[#059669] focus:ring-2 focus:ring-[#D1FAE5]"
          />
          <p className="mt-1 text-[11px] text-[#475569]">{t('auth.registrationCodeHint')}</p>
        </div>

        <label className="flex items-start gap-2.5 rounded-xl border border-slate-200 bg-[#F8FAF9] p-3 text-xs text-[#475569]">
          <input
            type="checkbox"
            checked={termsAccepted}
            onChange={(e) => setTermsAccepted(e.target.checked)}
            className="mt-0.5 h-4 w-4 accent-[#059669]"
          />
          <span>{t('auth.termsLabel')}</span>
        </label>

        {fieldError && <InlineBanner tone="error" message={fieldError} />}
        {apiError && <InlineBanner tone="error" message={apiError} />}

        <Button type="submit" size="lg" loading={submitting} className="w-full">
          <span>{submitting ? t('auth.creatingAccount') : t('auth.registerPasswordSubmit')}</span>
          {!submitting && <ArrowRight className="h-4 w-4" />}
        </Button>

        <div className="flex items-center justify-center gap-1.5 pt-1 text-xs text-[#475569]">
          <Smartphone className="h-3.5 w-3.5 text-[#059669]" />
          <span>{t('auth.alreadyRegistered')}</span>
          <button
            type="button"
            onClick={onSwitchToLogin}
            className="font-bold text-[#059669] hover:underline"
          >
            {t('auth.signIn')}
          </button>
        </div>
      </form>
    </div>
  );
}
