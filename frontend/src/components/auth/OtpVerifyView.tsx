import { useEffect, useState } from 'react';
import { ArrowLeft, CheckCircle2, Info, RefreshCw } from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import { authApi, AuthApiError } from '../../services/authApi';
import type { AuthSessionOut, OtpRequestOut } from '../../types/auth';
import { Button } from '../ui/Button';
import { InlineBanner } from '../ui/FeedbackStates';

interface OtpVerifyViewProps {
  mode: 'login' | 'register' | 'join';
  phone: string;
  initialChallenge: OtpRequestOut;
  onResendOtp: () => Promise<OtpRequestOut>;
  onVerified: (session: AuthSessionOut) => void;
  onChangeNumber: () => void;
}

export function OtpVerifyView({
  mode,
  phone,
  initialChallenge,
  onResendOtp,
  onVerified,
  onChangeNumber,
}: OtpVerifyViewProps) {
  const { t, mapError } = useTranslation();
  const [challenge, setChallenge] = useState<OtpRequestOut>(initialChallenge);
  const [otp, setOtp] = useState('');
  const [cooldown, setCooldown] = useState<number>(initialChallenge.resend_cooldown_seconds);
  const [verifying, setVerifying] = useState(false);
  const [resending, setResending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = window.setInterval(() => {
      setCooldown((prev) => (prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [cooldown]);

  const handleOtpChange = (raw: string) => {
    const cleaned = raw.replace(/\D/g, '').slice(0, 6);
    setOtp(cleaned);
    setError(null);
  };

  const handleVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    if (verifying) return;
    if (otp.length !== 6) {
      setError(t('auth.invalidOtp'));
      return;
    }

    setVerifying(true);
    setError(null);
    try {
      const session =
        mode === 'register'
          ? await authApi.verifyRegistrationOtp({
              challenge_id: challenge.challenge_id,
              phone,
              otp,
            })
          : mode === 'join'
            ? await authApi.verifyJoinOtp({
                challenge_id: challenge.challenge_id,
                phone,
                otp,
              })
            : await authApi.verifyLoginOtp({
                challenge_id: challenge.challenge_id,
                phone,
                otp,
              });
      onVerified(session);
    } catch (err) {
      setError(
        err instanceof AuthApiError ? mapError(err.status, err.detail) : mapError(undefined),
      );
    } finally {
      setVerifying(false);
    }
  };

  const handleResend = async () => {
    if (cooldown > 0 || resending) return;
    setResending(true);
    setError(null);
    try {
      const next = await onResendOtp();
      setChallenge(next);
      setCooldown(next.resend_cooldown_seconds);
      setOtp('');
    } catch (err) {
      setError(
        err instanceof AuthApiError ? mapError(err.status, err.detail) : mapError(undefined),
      );
    } finally {
      setResending(false);
    }
  };

  return (
    <div>
      <button
        type="button"
        onClick={onChangeNumber}
        className="inline-flex items-center gap-1.5 text-xs font-bold text-[#475569] hover:text-[#0F172A]"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        <span>{t('auth.changeNumber')}</span>
      </button>

      <h2 className="mt-3 text-2xl font-semibold tracking-tight text-[#0F172A]">
        {t('auth.otpTitle')}
      </h2>
      <p className="mt-1 text-sm text-[#475569]">
        {t('auth.otpSubtitle', { phone: challenge.masked_phone })}
      </p>

      {challenge.is_simulated && (
        <div className="mt-4 rounded-2xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
          <div className="flex items-start gap-2">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
            <p className="font-medium">{t('auth.devInboxNote')}</p>
          </div>
        </div>
      )}

      <form onSubmit={handleVerify} className="mt-5 space-y-4" noValidate>
        <div>
          <label htmlFor="otp-code" className="block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            {t('auth.otpLabel')}
          </label>
          <input
            id="otp-code"
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            placeholder="• • • • • •"
            maxLength={6}
            value={otp}
            onChange={(e) => handleOtpChange(e.target.value)}
            onPaste={(e) => {
              const pasted = e.clipboardData.getData('text').replace(/\D/g, '').slice(0, 6);
              if (pasted) {
                e.preventDefault();
                setOtp(pasted);
              }
            }}
            className="mt-1.5 min-h-[54px] w-full rounded-xl border border-slate-300 bg-[#F8FAF9] px-4 text-center font-mono text-2xl font-semibold tracking-[0.4em] text-[#0F172A] focus:border-[#059669] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#D1FAE5]"
          />
        </div>

        {error && <InlineBanner tone="error" message={error} />}

        <Button
          type="submit"
          size="lg"
          loading={verifying}
          disabled={verifying || otp.length !== 6}
          className="w-full"
        >
          {!verifying && <CheckCircle2 className="h-4 w-4" />}
          <span>{verifying ? t('auth.verifyingOtp') : t('auth.verifyOtp')}</span>
        </Button>
      </form>

      <div className="mt-5 flex items-center justify-between border-t border-slate-200 pt-4 text-xs">
        <span className="text-[#475569]">
          {cooldown > 0 ? t('auth.resendIn', { seconds: cooldown }) : t('auth.resendOtp')}
        </span>
        <button
          type="button"
          disabled={cooldown > 0 || resending}
          onClick={() => void handleResend()}
          className="inline-flex items-center gap-1 font-bold text-[#064E3B] disabled:text-slate-400"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${resending ? 'animate-spin' : ''}`} />
          <span>{t('auth.resendOtp')}</span>
        </button>
      </div>
    </div>
  );
}
