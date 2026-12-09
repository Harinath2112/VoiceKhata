import {
  Archive,
  ArrowDownLeft,
  ArrowUpRight,
  Ban,
  CheckCircle2,
  Clock,
  Shield,
  Sparkles,
  User,
} from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';

type BadgeTone = 'emerald' | 'amber' | 'rose' | 'slate' | 'sky';

const TONE_CLASSES: Record<BadgeTone, string> = {
  emerald: 'bg-[#D1FAE5] text-[#064E3B] border-emerald-200',
  amber: 'bg-amber-50 text-amber-900 border-amber-200',
  rose: 'bg-rose-50 text-rose-800 border-rose-200',
  slate: 'bg-slate-100 text-slate-700 border-slate-200',
  sky: 'bg-sky-50 text-sky-800 border-sky-200',
};

export function StatusBadge({
  label,
  tone = 'slate',
  icon,
}: {
  label: string;
  tone?: BadgeTone;
  icon?: React.ReactNode;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-bold ${TONE_CLASSES[tone]}`}
    >
      {icon}
      <span>{label}</span>
    </span>
  );
}

export function TxTypeBadge({ txType }: { txType: string }) {
  const { t } = useTranslation();
  if (txType === 'PAYMENT') {
    return (
      <StatusBadge
        label={t('tx.payment')}
        tone="emerald"
        icon={<ArrowDownLeft className="h-3 w-3" aria-hidden="true" />}
      />
    );
  }
  return (
    <StatusBadge
      label={t('tx.credit')}
      tone="amber"
      icon={<ArrowUpRight className="h-3 w-3" aria-hidden="true" />}
    />
  );
}

export function RoleBadge({ role }: { role: string }) {
  const { t } = useTranslation();
  return role === 'OWNER' ? (
    <StatusBadge label={t('common.owner')} tone="emerald" icon={<Shield className="h-3 w-3" />} />
  ) : (
    <StatusBadge label={t('common.employee')} tone="sky" icon={<User className="h-3 w-3" />} />
  );
}

export function AccountStatusBadge({ status }: { status: string }) {
  if (status === 'ACTIVE') {
    return <StatusBadge label="Active" tone="emerald" icon={<CheckCircle2 className="h-3 w-3" />} />;
  }
  if (status === 'PENDING') {
    return <StatusBadge label="Pending" tone="amber" icon={<Clock className="h-3 w-3" />} />;
  }
  if (status === 'ARCHIVED') {
    return <StatusBadge label="Archived" tone="slate" icon={<Archive className="h-3 w-3" />} />;
  }
  if (status === 'SIMULATED') {
    return <StatusBadge label="Simulated" tone="sky" icon={<Sparkles className="h-3 w-3" />} />;
  }
  return <StatusBadge label={status} tone="rose" icon={<Ban className="h-3 w-3" />} />;
}
