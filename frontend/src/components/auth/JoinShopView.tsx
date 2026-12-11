import { useState } from 'react';
import { ArrowLeft, ArrowRight, KeyRound, Users } from 'lucide-react';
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

interface JoinShopViewProps {
  onAuthenticated: (session: AuthSessionOut) => void;
  onSwitchToLogin: () => void;
}

export function JoinShopView({ onAuthenticated, onSwitchToLogin }: JoinShopViewProps) {
  const { t, mapError, locale } = useTranslation();
  const [phoneInput, setPhoneInput] = useState('');
  const [invitationId, setInvitationId] = useState('');
  const [invitationSecret, setInvitationSecret] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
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

    const check = validateIndianMobileInput(phoneInput);
    if (!check.valid || !check.normalized) {
      setFieldError(t('auth.invalidPhone'));
      return;
    }
    const parsedInvId = Number.parseInt(invitationId.trim(), 10);
    if (!Number.isFinite(parsedInvId) || parsedInvId < 1) {
      setFieldError(t('errors.validation'));
      return;
    }
    if (invitationSecret.trim().length < 8) {
      setFieldError(t('errors.invalidInvitationSecret'));
      return;
    }
    const pwCheck = validatePasswordInput(password, confirmPassword);
    if (!pwCheck.valid) {
      if (pwCheck.code === 'PASSWORD_TOO_SHORT') setFieldError(t('errors.passwordTooShort'));
      else if (pwCheck.code === 'PASSWORD_TOO_LONG') setFieldError(t('errors.passwordTooLong'));
      else setFieldError(t('errors.passwordMismatch'));
      return;
    }
    if (!termsAccepted) {
      setFieldError(t('errors.validation'));
      return;
    }

    setSubmitting(true);
    try {
      const session = await authApi.joinWithPassword({
        phone: check.normalized,
        password,
        confirm_password: confirmPassword,
        preferred_language: preferredLanguage,
        invitation_id: parsedInvId,
        invitation_secret: invitationSecret.trim(),
        terms_accepted: true,
      });
      setPassword('');
      setConfirmPassword('');
      setInvitationSecret('');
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

      <div className="mb-5">
        <span className="inline-flex items-center gap-1.5 rounded-full bg-[#D1FAE5] px-3 py-1 text-xs font-bold text-[#064E3B]">
          <Users className="h-3.5 w-3.5" />
          {t('auth.joinBadge')}
        </span>
        <h2 className="mt-3 text-2xl font-semibold tracking-tight text-[#0F172A]">
          {t('auth.joinTitle')}
        </h2>
        <p className="mt-1 text-sm text-[#475569]">{t('auth.joinSubtitle')}</p>
      </div>

      <form onSubmit={handleSubmit} className="space-y-3.5" noValidate>
        <div>
          <label htmlFor="join-phone" className="mb-1 block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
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
              autoComplete="username"
              placeholder={t('auth.phonePlaceholder')}
              value={phoneInput}
              onChange={(e) => setPhoneInput(e.target.value)}
              className="min-h-[46px] w-full px-3.5 text-sm text-[#0F172A] outline-none placeholder:text-slate-400"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="join-invitation-id" className="mb-1 block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
              {t('auth.invitationIdLabel')}
            </label>
            <input
              id="join-invitation-id"
              type="text"
              inputMode="numeric"
              autoComplete="off"
              placeholder={t('auth.invitationIdPlaceholder')}
              value={invitationId}
              onChange={(e) => setInvitationId(e.target.value.replace(/[^\d]/g, ''))}
              className="min-h-[46px] w-full rounded-xl border border-slate-300 bg-white px-3.5 text-sm text-[#0F172A] outline-none focus:border-[#059669] focus:ring-2 focus:ring-[#D1FAE5]"
            />
          </div>

          <div>
            <label htmlFor="join-lang" className="mb-1 block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
              {t('auth.shopDefaultLangLabel')}
            </label>
            <select
              id="join-lang"
              value={preferredLanguage}
              onChange={(e) => setPreferredLanguage(e.target.value as R3Language)}
              className="min-h-[46px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm text-[#0F172A] outline-none focus:border-[#059669] focus:ring-2 focus:ring-[#D1FAE5]"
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
          id="join-invitation-secret"
          label={t('auth.invitationSecretLabel')}
          value={invitationSecret}
          onChange={setInvitationSecret}
          placeholder={t('auth.invitationSecretPlaceholder')}
          autoComplete="off"
        />

        <PasswordInput
          id="join-password"
          label={t('auth.passwordLabel')}
          value={password}
          onChange={setPassword}
          placeholder={t('auth.passwordPlaceholder')}
          autoComplete="new-password"
          describedBy="join-pw-guide"
        />
        <p id="join-pw-guide" className="text-[11px] text-[#475569]">
          {t('auth.passwordGuidance')} ({t('auth.passwordLengthCount', { count: getUnicodeCodePointLength(password) })})
        </p>

        <PasswordInput
          id="join-confirm-password"
          label={t('auth.confirmPasswordLabel')}
          value={confirmPassword}
          onChange={setConfirmPassword}
          placeholder={t('auth.confirmPasswordPlaceholder')}
          autoComplete="new-password"
        />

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
          <span>{submitting ? t('auth.joiningShop') : t('auth.joinPasswordSubmit')}</span>
          {!submitting && <ArrowRight className="h-4 w-4" />}
        </Button>

        <div className="flex items-center justify-center gap-1.5 pt-1 text-xs text-[#475569]">
          <KeyRound className="h-3.5 w-3.5 text-[#059669]" />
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
