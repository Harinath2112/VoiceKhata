import { useState } from 'react';
import { ArrowLeft, KeyRound, ShieldAlert } from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import {
  authApi,
  AuthApiError,
  getUnicodeCodePointLength,
  validateIndianMobileInput,
  validatePasswordInput,
} from '../../services/authApi';
import { Button } from '../ui/Button';
import { InlineBanner } from '../ui/FeedbackStates';
import { PasswordInput } from './PasswordInput';

interface RecoverPasswordViewProps {
  onRecovered: (message: string) => void;
  onSwitchToLogin: () => void;
}

export function RecoverPasswordView({ onRecovered, onSwitchToLogin }: RecoverPasswordViewProps) {
  const { t, mapError } = useTranslation();
  const [phoneInput, setPhoneInput] = useState('');
  const [recoveryCode, setRecoveryCode] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setFieldError(null);
    setApiError(null);

    const phoneCheck = validateIndianMobileInput(phoneInput);
    if (!phoneCheck.valid) {
      setFieldError(t('auth.invalidPhone'));
      return;
    }
    if (recoveryCode.trim().length < 8) {
      setFieldError(t('errors.invalidRecoveryCode'));
      return;
    }
    const pwCheck = validatePasswordInput(newPassword, confirmPassword);
    if (!pwCheck.valid) {
      if (pwCheck.code === 'PASSWORD_TOO_SHORT') setFieldError(t('errors.passwordTooShort'));
      else if (pwCheck.code === 'PASSWORD_TOO_LONG') setFieldError(t('errors.passwordTooLong'));
      else setFieldError(t('errors.passwordMismatch'));
      return;
    }

    setSubmitting(true);
    try {
      await authApi.recoverPassword({
        phone: phoneCheck.normalized,
        recovery_code: recoveryCode.trim(),
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      setRecoveryCode('');
      setNewPassword('');
      setConfirmPassword('');
      onRecovered(t('auth.recoverSuccess'));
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
        <KeyRound className="h-3.5 w-3.5" />
        {t('auth.forgotPassword')}
      </div>
      <h2 className="mt-3 text-2xl font-semibold tracking-tight text-[#0F172A]">
        {t('auth.recoverTitle')}
      </h2>
      <p className="mt-1 text-sm text-[#475569]">{t('auth.recoverSubtitle')}</p>

      <form onSubmit={handleSubmit} className="mt-5 space-y-3.5" noValidate>
        <div>
          <label htmlFor="recover-phone" className="mb-1 block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            {t('auth.phoneLabel')}
          </label>
          <div className="flex overflow-hidden rounded-xl border border-slate-300 bg-white focus-within:border-[#059669] focus-within:ring-2 focus-within:ring-[#D1FAE5]">
            <span className="flex items-center border-r border-slate-200 bg-[#F8FAF9] px-3.5 text-sm font-bold text-[#0F172A]">
              +91
            </span>
            <input
              id="recover-phone"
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

        <div>
          <label htmlFor="recover-code" className="mb-1 block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            {t('auth.recoveryCodeLabel')}
          </label>
          <input
            id="recover-code"
            type="text"
            autoComplete="off"
            placeholder={t('auth.recoveryCodePlaceholder')}
            value={recoveryCode}
            onChange={(e) => setRecoveryCode(e.target.value)}
            className="min-h-[46px] w-full rounded-xl border border-slate-300 bg-white px-3.5 font-mono text-sm text-[#0F172A] outline-none focus:border-[#059669] focus:ring-2 focus:ring-[#D1FAE5]"
          />
        </div>

        <PasswordInput
          id="recover-new-password"
          label={t('auth.newPasswordLabel')}
          value={newPassword}
          onChange={setNewPassword}
          placeholder={t('auth.passwordPlaceholder')}
          autoComplete="new-password"
          describedBy="recover-pw-guide"
        />
        <p id="recover-pw-guide" className="text-[11px] text-[#475569]">
          {t('auth.passwordGuidance')} ({t('auth.passwordLengthCount', { count: getUnicodeCodePointLength(newPassword) })})
        </p>

        <PasswordInput
          id="recover-confirm-password"
          label={t('auth.confirmPasswordLabel')}
          value={confirmPassword}
          onChange={setConfirmPassword}
          placeholder={t('auth.confirmPasswordPlaceholder')}
          autoComplete="new-password"
        />

        {fieldError && <InlineBanner tone="error" message={fieldError} />}
        {apiError && <InlineBanner tone="error" message={apiError} />}

        <Button type="submit" size="lg" loading={submitting} className="w-full">
          {submitting ? t('auth.submitting') : t('auth.recoverSubmit')}
        </Button>
      </form>

      <div className="mt-4 flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
        <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
        <span>{t('auth.recoveryLostLimitation')}</span>
      </div>
    </div>
  );
}
