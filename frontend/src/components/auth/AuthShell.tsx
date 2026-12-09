import type { ReactNode } from 'react';
import { ShieldCheck, Sparkles } from 'lucide-react';
import { BrandLogo } from '../ui/BrandLogo';

interface AuthShellProps {
  children: ReactNode;
}

export function AuthShell({ children }: AuthShellProps) {
  return (
    <div className="min-h-screen bg-[#F8FAF9] text-[#0F172A] lg:grid lg:grid-cols-12">
      <aside className="relative overflow-hidden bg-gradient-to-br from-[#064E3B] via-[#065F46] to-[#047857] px-6 py-7 text-white lg:col-span-5 lg:flex lg:flex-col lg:justify-between lg:px-10 lg:py-12">
        <div className="pointer-events-none absolute -right-16 -top-16 h-56 w-56 rounded-full bg-[#D1FAE5]/15 blur-3xl" />
        <div className="pointer-events-none absolute -bottom-20 -left-16 h-64 w-64 rounded-full bg-amber-300/10 blur-3xl" />

        <div className="relative z-10">
          <BrandLogo light />

          <div className="mt-8 hidden lg:block">
            <div className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/30 bg-white/10 px-3 py-1 text-xs font-semibold text-[#D1FAE5]">
              <Sparkles className="h-3.5 w-3.5" />
              <span>Your voice. Your business. Your khata.</span>
            </div>
            <h1 className="mt-4 text-3xl font-semibold leading-tight tracking-tight text-white">
              Replace handwritten bahi-khata with voice-first clarity.
            </h1>
            <p className="mt-3 text-sm leading-relaxed text-emerald-100/90">
              Record customer udhaar and repayments in seconds, manage team access securely, and
              keep every rupee accurate in your shop&apos;s isolated ledger.
            </p>

            <div
              aria-hidden="true"
              className="mt-8 flex items-end gap-1.5 rounded-2xl border border-white/15 bg-black/15 p-4"
            >
              {[22, 42, 68, 36, 82, 54, 92, 46, 72, 34, 60, 30].map((h, i) => (
                <span
                  key={i}
                  style={{ height: `${Math.round(h * 0.45)}px` }}
                  className="w-2 rounded-full bg-[#D1FAE5]/75"
                />
              ))}
              <span className="ml-auto text-[11px] font-bold text-[#D1FAE5]">
                Speak • Record • Collect
              </span>
            </div>
          </div>
        </div>

        <div className="relative z-10 mt-6 hidden items-center gap-2 text-xs text-emerald-100/85 lg:flex">
          <ShieldCheck className="h-4 w-4 text-[#D1FAE5]" />
          <span>OTP-secured accounts • Server-verified shop isolation</span>
        </div>
      </aside>

      <main className="flex items-center justify-center px-4 py-8 sm:px-6 lg:col-span-7 lg:px-12">
        <div className="vk-animate-in w-full max-w-md rounded-3xl border border-slate-200/90 bg-white p-6 shadow-vk-elevated sm:p-8">
          {children}
        </div>
      </main>
    </div>
  );
}
