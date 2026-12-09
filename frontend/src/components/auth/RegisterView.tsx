import { useState } from 'react';
import { ArrowRight, Loader2, MapPin, Smartphone, Store } from 'lucide-react';
import { authApi, AuthApiError, validateIndianMobileInput } from '../../services/authApi';
import { R3_LANGUAGE_OPTIONS, type OtpRequestOut, type R3Language } from '../../types/auth';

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
  const [shopName, setShopName] = useState('');
  const [location, setLocation] = useState('');
  const [phoneInput, setPhoneInput] = useState('');
  const [preferredLanguage, setPreferredLanguage] = useState<R3Language>('en-IN');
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
      setApiError(err instanceof AuthApiError ? err.detail : 'Unable to start registration.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <h2 className="text-2xl font-extrabold text-stone-900">Create your shop account</h2>
      <p className="mt-1.5 text-sm text-stone-600">
        Start a clean digital khata for your store with mobile OTP verification.
      </p>

      <form onSubmit={handleSubmit} className="mt-5 space-y-3.5" noValidate>
        <div>
          <label htmlFor="reg-shop-name" className="block text-xs font-bold uppercase tracking-wider text-stone-700">
            Shop Name
          </label>
          <div className="mt-1 flex items-center rounded-xl border border-stone-300 bg-stone-50 focus-within:border-emerald-700 focus-within:bg-white focus-within:ring-2 focus-within:ring-emerald-200">
            <Store className="ml-3 h-4 w-4 text-emerald-700" />
            <input
              id="reg-shop-name"
              type="text"
              placeholder="e.g., Balaji Kirana & General Store"
              value={shopName}
              onChange={(e) => setShopName(e.target.value)}
              className="min-h-[46px] w-full bg-transparent px-3 text-sm font-semibold text-stone-900 outline-none"
            />
          </div>
        </div>

        <div>
          <label htmlFor="reg-location" className="block text-xs font-bold uppercase tracking-wider text-stone-700">
            Shop Location / City
          </label>
          <div className="mt-1 flex items-center rounded-xl border border-stone-300 bg-stone-50 focus-within:border-emerald-700 focus-within:bg-white focus-within:ring-2 focus-within:ring-emerald-200">
            <MapPin className="ml-3 h-4 w-4 text-emerald-700" />
            <input
              id="reg-location"
              type="text"
              placeholder="e.g., Kukatpally, Hyderabad"
              value={location}
              onChange={(e) => setLocation(e.target.value)}
              className="min-h-[46px] w-full bg-transparent px-3 text-sm font-semibold text-stone-900 outline-none"
            />
          </div>
        </div>

        <div>
          <label htmlFor="reg-phone" className="block text-xs font-bold uppercase tracking-wider text-stone-700">
            Owner Mobile Number
          </label>
          <div className="mt-1 flex items-center rounded-xl border border-stone-300 bg-stone-50 focus-within:border-emerald-700 focus-within:bg-white focus-within:ring-2 focus-within:ring-emerald-200">
            <span className="flex items-center gap-1 border-r border-stone-300 px-3 text-sm font-bold text-stone-700">
              <Smartphone className="h-4 w-4 text-emerald-700" />
              <span>+91</span>
            </span>
            <input
              id="reg-phone"
              type="tel"
              inputMode="numeric"
              autoComplete="tel"
              placeholder="98765 43210"
              value={phoneInput}
              onChange={(e) => setPhoneInput(e.target.value)}
              className="min-h-[46px] w-full bg-transparent px-3 text-sm font-semibold text-stone-900 outline-none"
            />
          </div>
        </div>

        <div>
          <label htmlFor="reg-lang" className="block text-xs font-bold uppercase tracking-wider text-stone-700">
            Preferred Language
          </label>
          <select
            id="reg-lang"
            value={preferredLanguage}
            onChange={(e) => setPreferredLanguage(e.target.value as R3Language)}
            className="mt-1 min-h-[46px] w-full rounded-xl border border-stone-300 bg-stone-50 px-3 text-sm font-semibold text-stone-900 focus:border-emerald-700 focus:bg-white focus:outline-none focus:ring-2 focus:ring-emerald-200"
          >
            {R3_LANGUAGE_OPTIONS.map((opt) => (
              <option key={opt.code} value={opt.code}>
                {opt.nativeLabel} — {opt.label}
              </option>
            ))}
          </select>
        </div>

        <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-stone-200 bg-stone-50 p-3 text-xs text-stone-700">
          <input
            type="checkbox"
            checked={termsAccepted}
            onChange={(e) => setTermsAccepted(e.target.checked)}
            className="mt-0.5 h-4 w-4 rounded border-stone-300 text-emerald-800 focus:ring-emerald-500"
          />
          <span>
            I acknowledge the <strong>draft development Terms &amp; Privacy notice</strong> and
            understand that customer khata records belong strictly to my shop account.
          </span>
        </label>

        {fieldError && (
          <p role="alert" className="text-xs font-semibold text-red-700">
            {fieldError}
          </p>
        )}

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
              <span>Verify Mobile &amp; Create Shop</span>
              <ArrowRight className="h-4 w-4" />
            </>
          )}
        </button>
      </form>

      <div className="mt-5 border-t border-stone-200 pt-4 text-center text-sm text-stone-600">
        Already registered?{' '}
        <button
          type="button"
          onClick={onSwitchToLogin}
          className="font-bold text-emerald-800 underline-offset-2 hover:underline"
        >
          Sign in instead
        </button>
      </div>
    </div>
  );
}
