import { useEffect, useState } from 'react';
import { ArrowLeft, CheckCircle2, Info, Loader2, RefreshCw } from 'lucide-react';
import { authApi, AuthApiError } from '../../services/authApi';
import type { AuthSessionOut, OtpRequestOut } from '../../types/auth';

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
      setError('Enter the 6-digit verification code.');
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
      setError(err instanceof AuthApiError ? err.detail : 'OTP verification failed.');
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
      setError(err instanceof AuthApiError ? err.detail : 'Could not resend OTP.');
    } finally {
      setResending(false);
    }
  };

  return (
    <div>
      <button
        type="button"
        onClick={onChangeNumber}
        className="inline-flex items-center gap-1.5 text-xs font-bold text-stone-600 hover:text-stone-900"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        <span>Change mobile number</span>
      </button>

      <h2 className="mt-3 text-2xl font-extrabold text-stone-900">Enter 6-digit OTP</h2>
      <p className="mt-1 text-sm text-stone-600">
        Sent to <span className="font-bold text-stone-900">{challenge.masked_phone}</span>
      </p>

      {challenge.is_simulated && (
        <div className="mt-4 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
          <div className="flex items-start gap-2">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
            <div>
              <p className="font-bold">Development Simulation Mode (No Real SMS Sent)</p>
              {challenge.dev_otp ? (
                <p className="mt-0.5">
                  Test OTP:{' '}
                  <span className="rounded bg-amber-200 px-1.5 py-0.5 font-mono text-sm font-extrabold">
                    {challenge.dev_otp}
                  </span>
                </p>
              ) : (
                <p className="mt-0.5">
                  If an active account exists, check your local development OTP log.
                </p>
              )}
            </div>
          </div>
        </div>
      )}

      <form onSubmit={handleVerify} className="mt-5 space-y-4" noValidate>
        <div>
          <label htmlFor="otp-code" className="block text-xs font-bold uppercase tracking-wider text-stone-700">
            Verification Code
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
            className="mt-1.5 min-h-[54px] w-full rounded-xl border border-stone-300 bg-stone-50 px-4 text-center font-mono text-2xl font-extrabold tracking-[0.4em] text-stone-900 focus:border-emerald-700 focus:bg-white focus:outline-none focus:ring-2 focus:ring-emerald-200"
          />
        </div>

        {error && (
          <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-semibold text-red-800">
            {error}
          </div>
        )}

        <button
          type="submit"
          disabled={verifying || otp.length !== 6}
          className="flex min-h-[50px] w-full items-center justify-center gap-2 rounded-xl bg-emerald-800 px-4 text-sm font-bold text-white shadow-sm transition hover:bg-emerald-900 focus:outline-none focus:ring-4 focus:ring-emerald-200 disabled:opacity-55"
        >
          {verifying ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Verifying...</span>
            </>
          ) : (
            <>
              <CheckCircle2 className="h-4 w-4" />
              <span>{mode === 'register' ? 'Verify & Open Shop' : 'Verify & Sign In'}</span>
            </>
          )}
        </button>
      </form>

      <div className="mt-5 flex items-center justify-between border-t border-stone-200 pt-4 text-xs">
        <span className="text-stone-500">
          {cooldown > 0 ? `Resend available in ${cooldown}s` : 'Did not receive the code?'}
        </span>
        <button
          type="button"
          disabled={cooldown > 0 || resending}
          onClick={() => void handleResend()}
          className="inline-flex items-center gap-1 font-bold text-emerald-800 disabled:text-stone-400"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${resending ? 'animate-spin' : ''}`} />
          <span>Resend OTP</span>
        </button>
      </div>
    </div>
  );
}
