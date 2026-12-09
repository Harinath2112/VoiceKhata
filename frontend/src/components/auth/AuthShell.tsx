import type { ReactNode } from 'react';
import { ShieldCheck, Sparkles } from 'lucide-react';

interface AuthShellProps {
  children: ReactNode;
}

export function AuthShell({ children }: AuthShellProps) {
  return (
    <div className="min-h-screen bg-stone-50 text-stone-900 lg:grid lg:grid-cols-12">
      {/* Left Brand Showcase (Desktop) & Compact Banner (Mobile) */}
      <aside className="relative overflow-hidden bg-gradient-to-br from-emerald-950 via-emerald-900 to-teal-900 px-6 py-8 text-white lg:col-span-5 lg:flex lg:flex-col lg:justify-between lg:px-10 lg:py-12">
        <div className="pointer-events-none absolute -right-16 -top-16 h-56 w-56 rounded-full bg-amber-400/15 blur-3xl" />
        <div className="pointer-events-none absolute -bottom-20 -left-16 h-64 w-64 rounded-full bg-emerald-400/15 blur-3xl" />

        <div className="relative z-10">
          <div className="flex items-center gap-3">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-amber-300 to-amber-500 text-lg font-black text-emerald-950 shadow-lg">
              VK
            </div>
            <div>
              <h1 className="text-xl font-extrabold tracking-tight">VoiceKhata</h1>
              <p className="text-xs font-medium text-emerald-200">
                Speak. Record. Remind. Collect.
              </p>
            </div>
          </div>

          <div className="mt-8 hidden lg:block">
            <div className="inline-flex items-center gap-1.5 rounded-full border border-emerald-700/80 bg-emerald-950/60 px-3 py-1 text-xs font-semibold text-amber-300">
              <Sparkles className="h-3.5 w-3.5" />
              <span>Voice-First Digital Khata for Indian Shops</span>
            </div>
            <h2 className="mt-4 text-3xl font-extrabold leading-tight text-white">
              Your shop&apos;s credit ledger, secured by mobile OTP.
            </h2>
            <p className="mt-3 text-sm leading-relaxed text-emerald-100/90">
              Track customer udhaar, record repayments by voice in 5 Indian languages, and keep
              every rupee accurate in your own isolated shop account.
            </p>

            {/* Voice Waveform Visual Motif */}
            <div
              aria-hidden="true"
              className="mt-8 flex items-end gap-1.5 rounded-2xl border border-emerald-700/60 bg-emerald-950/50 p-4"
            >
              {[22, 40, 65, 36, 78, 52, 90, 44, 70, 32, 58, 28].map((h, i) => (
                <span
                  key={i}
                  style={{ height: `${Math.round(h * 0.45)}px` }}
                  className="w-2 rounded-full bg-gradient-to-t from-emerald-400 to-amber-300 opacity-85"
                />
              ))}
              <span className="ml-3 text-xs font-semibold text-emerald-200">
                English • हिन्दी • తెలుగు • ಕನ್ನಡ • தமிழ்
              </span>
            </div>
          </div>
        </div>

        <div className="relative z-10 mt-6 hidden items-center gap-2 text-xs text-emerald-200/90 lg:flex">
          <ShieldCheck className="h-4 w-4 text-amber-300" />
          <span>Every new shop starts clean with ₹0 balance and zero sample clutter.</span>
        </div>
      </aside>

      {/* Right Authentication Card Area */}
      <main className="flex items-center justify-center px-4 py-8 sm:px-6 lg:col-span-7 lg:px-12">
        <div className="w-full max-w-md rounded-3xl border border-stone-200/90 bg-white p-6 shadow-xl shadow-stone-200/60 sm:p-8">
          {children}
        </div>
      </main>
    </div>
  );
}
