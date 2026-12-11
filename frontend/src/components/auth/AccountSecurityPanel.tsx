import { useState } from 'react';
import { Copy, Download, KeyRound, Lock, ShieldCheck } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { useTranslation } from '../../hooks/useTranslation';
import {
  authApi,
  AuthApiError,
  getUnicodeCodePointLength,
  validatePasswordInput,
} from '../../services/authApi';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { InlineBanner } from '../ui/FeedbackStates';
import { copyTextToClipboard } from '../../utils/clipboard';
import { PasswordInput } from './PasswordInput';

export function AccountSecurityPanel() {
  const { accessToken, user, forceClearSession } = useAuth();
  const { t, mapError } = useTranslation();

  // Change password state
  const [currentPw, setCurrentPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [confirmPw, setConfirmPw] = useState('');
  const [pwBusy, setPwBusy] = useState(false);
  const [pwError, setPwError] = useState<string | null>(null);

  // Recovery codes state (plaintext kept strictly in memory until dismissed)
  const [rcCurrentPw, setRcCurrentPw] = useState('');
  const [rcBusy, setRcBusy] = useState(false);
  const [rcError, setRcError] = useState<string | null>(null);
  const [rcNotice, setRcNotice] = useState<string | null>(null);
  const [generatedCodes, setGeneratedCodes] = useState<string[] | null>(null);

  if (!accessToken || !user) return null;

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (pwBusy) return;
    setPwError(null);
    if (!currentPw) {
      setPwError(t('errors.invalidCredentials'));
      return;
    }
    const check = validatePasswordInput(newPw, confirmPw);
    if (!check.valid) {
      if (check.code === 'PASSWORD_TOO_SHORT') setPwError(t('errors.passwordTooShort'));
      else if (check.code === 'PASSWORD_TOO_LONG') setPwError(t('errors.passwordTooLong'));
      else setPwError(t('errors.passwordMismatch'));
      return;
    }
    setPwBusy(true);
    try {
      await authApi.changePassword(accessToken, {
        current_password: currentPw,
        new_password: newPw,
        confirm_password: confirmPw,
      });
      setCurrentPw('');
      setNewPw('');
      setConfirmPw('');
      setGeneratedCodes(null);
      forceClearSession();
    } catch (err) {
      setPwError(
        err instanceof AuthApiError ? mapError(err.status, err.detail) : mapError(undefined),
      );
    } finally {
      setPwBusy(false);
    }
  };

  const handleRegenerateCodes = async (e: React.FormEvent) => {
    e.preventDefault();
    if (rcBusy) return;
    setRcError(null);
    setRcNotice(null);
    if (!rcCurrentPw) {
      setRcError(t('errors.invalidCredentials'));
      return;
    }
    setRcBusy(true);
    try {
      const res = await authApi.regenerateRecoveryCodes(accessToken, rcCurrentPw);
      setRcCurrentPw('');
      setGeneratedCodes(res.codes);
    } catch (err) {
      setRcError(
        err instanceof AuthApiError ? mapError(err.status, err.detail) : mapError(undefined),
      );
    } finally {
      setRcBusy(false);
    }
  };

  const handleCopyCodes = async () => {
    if (!generatedCodes) return;
    setRcError(null);
    setRcNotice(null);
    const copied = await copyTextToClipboard(generatedCodes.join('\n'));
    if (copied) {
      setRcNotice(t('auth.codesCopied'));
    } else {
      setRcError(t('auth.copyFailed'));
    }
  };

  const handleDownloadCodes = () => {
    if (!generatedCodes) return;
    const blob = new Blob([generatedCodes.join('\n') + '\n'], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'voicekhata-recovery-codes.txt';
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleDismissCodes = () => {
    setGeneratedCodes(null);
    setRcNotice(null);
  };

  return (
    <Card className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-[#059669]" />
          <h2 className="text-sm font-semibold text-[#0F172A]">{t('auth.accountSecurityTitle')}</h2>
        </div>
        {!user.phone_verified && (
          <span className="rounded-full bg-amber-50 px-2.5 py-1 text-[11px] font-semibold text-amber-800">
            {t('auth.unverifiedPhoneNotice')}
          </span>
        )}
      </div>

      {/* Change Password */}
      <form onSubmit={handleChangePassword} className="space-y-3 border-t border-slate-100 pt-4" noValidate>
        <div className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-[#0F172A]">
          <Lock className="h-3.5 w-3.5 text-[#059669]" />
          <span>{t('auth.changePasswordTitle')}</span>
        </div>
        <PasswordInput
          id="sec-current-pw"
          label={t('auth.currentPasswordLabel')}
          value={currentPw}
          onChange={setCurrentPw}
          autoComplete="current-password"
        />
        <PasswordInput
          id="sec-new-pw"
          label={t('auth.newPasswordLabel')}
          value={newPw}
          onChange={setNewPw}
          placeholder={t('auth.passwordPlaceholder')}
          autoComplete="new-password"
          describedBy="sec-pw-guide"
        />
        <p id="sec-pw-guide" className="text-[11px] text-[#475569]">
          {t('auth.passwordGuidance')} ({t('auth.passwordLengthCount', { count: getUnicodeCodePointLength(newPw) })})
        </p>
        <PasswordInput
          id="sec-confirm-pw"
          label={t('auth.confirmPasswordLabel')}
          value={confirmPw}
          onChange={setConfirmPw}
          placeholder={t('auth.confirmPasswordPlaceholder')}
          autoComplete="new-password"
        />
        {pwError && <InlineBanner tone="error" message={pwError} />}
        <Button type="submit" size="md" loading={pwBusy}>
          {pwBusy ? t('auth.submitting') : t('auth.changePasswordSubmit')}
        </Button>
      </form>

      {/* Recovery Codes */}
      <div className="space-y-3 border-t border-slate-100 pt-4">
        <div className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-[#0F172A]">
          <KeyRound className="h-3.5 w-3.5 text-[#059669]" />
          <span>{t('auth.recoveryCodesTitle')}</span>
        </div>
        <p className="text-xs text-[#475569]">{t('auth.recoveryCodesDesc')}</p>

        {generatedCodes ? (
          <div className="space-y-3 rounded-2xl border border-emerald-300 bg-[#ECFDF5] p-4">
            <InlineBanner tone="warning" message={t('auth.recoveryCodesWarning')} />
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {generatedCodes.map((code) => (
                <code
                  key={code}
                  className="rounded-lg border border-emerald-200 bg-white px-2.5 py-1.5 text-center font-mono text-xs font-bold text-[#0F172A]"
                >
                  {code}
                </code>
              ))}
            </div>
            {rcError && <InlineBanner tone="error" message={rcError} />}
            {rcNotice && <InlineBanner tone="success" message={rcNotice} />}
            <div className="flex flex-wrap gap-2">
              <Button type="button" size="sm" variant="outline" onClick={() => void handleCopyCodes()}>
                <Copy className="h-3.5 w-3.5" />
                {t('auth.copyCodes')}
              </Button>
              <Button type="button" size="sm" variant="outline" onClick={handleDownloadCodes}>
                <Download className="h-3.5 w-3.5" />
                {t('auth.downloadCodes')}
              </Button>
              <Button type="button" size="sm" onClick={handleDismissCodes}>
                {t('auth.dismissCodes')}
              </Button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleRegenerateCodes} className="space-y-3" noValidate>
            <PasswordInput
              id="rc-current-pw"
              label={t('auth.currentPasswordLabel')}
              value={rcCurrentPw}
              onChange={setRcCurrentPw}
              autoComplete="current-password"
            />
            {rcError && <InlineBanner tone="error" message={rcError} />}
            <Button type="submit" size="md" variant="outline" loading={rcBusy}>
              {rcBusy ? t('auth.submitting') : t('auth.regenerateRecoveryCodes')}
            </Button>
          </form>
        )}
      </div>
    </Card>
  );
}
