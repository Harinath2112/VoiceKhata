interface BrandLogoProps {
  compact?: boolean;
  light?: boolean;
}

export function BrandLogo({ compact = false, light = false }: BrandLogoProps) {
  return (
    <div className="inline-flex items-center gap-2.5">
      <div
        className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl shadow-sm ${
          light ? 'bg-white/15 ring-1 ring-white/25' : 'bg-[#064E3B]'
        }`}
        aria-hidden="true"
      >
        <svg viewBox="0 0 32 32" className="h-6 w-6" fill="none">
          <rect x="5" y="4" width="14" height="24" rx="3" stroke="#D1FAE5" strokeWidth="2.2" />
          <path d="M9 10h6M9 15h6M9 20h4" stroke="#D1FAE5" strokeWidth="2" strokeLinecap="round" />
          <path
            d="M23 11.5v9M27 14v4"
            stroke="#34D399"
            strokeWidth="2.4"
            strokeLinecap="round"
          />
        </svg>
      </div>
      {!compact && (
        <div className="leading-tight">
          <div className={`text-base font-semibold tracking-tight ${light ? 'text-white' : 'text-[#0F172A]'}`}>
            VoiceKhata
          </div>
          <div className={`text-[11px] font-medium ${light ? 'text-emerald-100/90' : 'text-[#64748B]'}`}>
            Your voice. Your khata.
          </div>
        </div>
      )}
    </div>
  );
}
