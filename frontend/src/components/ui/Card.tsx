import type { ReactNode } from 'react';

interface CardProps {
  children: ReactNode;
  className?: string;
}

export function Card({ children, className = '' }: CardProps) {
  return (
    <div
      className={`rounded-2xl border border-slate-200/90 bg-white shadow-vk-card ${className}`}
    >
      {children}
    </div>
  );
}

interface SummaryCardProps {
  label: string;
  value: string | number;
  subtext?: string;
  icon: ReactNode;
  tone?: 'emerald' | 'amber' | 'slate' | 'rose';
}

const TONE_MAP = {
  emerald: 'bg-emerald-50 text-[#059669]',
  amber: 'bg-amber-50 text-amber-600',
  slate: 'bg-slate-100 text-slate-600',
  rose: 'bg-rose-50 text-rose-600',
};

export function SummaryCard({
  label,
  value,
  subtext,
  icon,
  tone = 'emerald',
}: SummaryCardProps) {
  return (
    <Card className="p-4 transition hover:shadow-vk-elevated">
      <div className="flex items-start justify-between gap-2">
        <span className="text-xs font-semibold text-[#64748B]">{label}</span>
        <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl ${TONE_MAP[tone]}`}>
          {icon}
        </span>
      </div>
      <div className="mt-2.5 text-2xl font-bold tracking-tight text-[#0F172A] tabular-nums">
        {value}
      </div>
      {subtext && <div className="mt-1 text-[11px] font-medium text-[#64748B]">{subtext}</div>}
    </Card>
  );
}
