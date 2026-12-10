import type { ReactNode } from 'react';
import { AlertCircle, CheckCircle2, Info, RefreshCw } from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import { Button } from './Button';
import { Card } from './Card';

export function InlineBanner({
  tone = 'info',
  title,
  message,
}: {
  tone?: 'error' | 'success' | 'info' | 'warning';
  title?: string;
  message: string;
}) {
  const styles = {
    error: 'border-red-200 bg-red-50 text-red-900',
    success: 'border-emerald-200 bg-emerald-50 text-[#064E3B]',
    info: 'border-sky-200 bg-sky-50 text-sky-900',
    warning: 'border-amber-200 bg-amber-50 text-amber-950',
  }[tone];

  const Icon = tone === 'error' ? AlertCircle : tone === 'success' ? CheckCircle2 : Info;

  return (
    <div
      role={tone === 'error' ? 'alert' : 'status'}
      className={`flex items-start gap-2.5 rounded-2xl border px-4 py-3 text-xs ${styles}`}
    >
      <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
      <div>
        {title && <div className="font-semibold">{title}</div>}
        <div className={title ? 'mt-0.5 font-medium' : 'font-semibold'}>{message}</div>
      </div>
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon: ReactNode;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <Card className="border-dashed p-8 text-center">
      <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-[#D1FAE5]/70 text-[#064E3B]">
        {icon}
      </div>
      <h3 className="mt-3 text-sm font-semibold text-[#0F172A]">{title}</h3>
      <p className="mx-auto mt-1 max-w-sm text-xs text-[#64748B]">{description}</p>
      {action && <div className="mt-4 flex justify-center">{action}</div>}
    </Card>
  );
}

export function ErrorState({
  message,
  onRetry,
  retryLabel,
}: {
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
}) {
  const { t } = useTranslation();
  return (
    <Card className="border-red-200 bg-red-50/60 p-6 text-center">
      <AlertCircle className="mx-auto h-7 w-7 text-red-600" aria-hidden="true" />
      <p className="mt-2 text-sm font-bold text-red-900">{message}</p>
      {onRetry && (
        <div className="mt-3">
          <Button type="button" variant="outline" size="sm" onClick={onRetry}>
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            {retryLabel ?? t('common.retry')}
          </Button>
        </div>
      )}
    </Card>
  );
}

export function SkeletonBlock({ className = '' }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={`animate-pulse motion-reduce:animate-none rounded-xl bg-slate-200/80 ${className}`}
    />
  );
}

export function TabLoadingSkeleton() {
  return (
    <div className="space-y-4" aria-busy="true">
      <div className="flex items-center justify-between gap-3">
        <SkeletonBlock className="h-8 w-44" />
        <SkeletonBlock className="h-9 w-28" />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <SkeletonBlock className="h-24" />
        <SkeletonBlock className="h-24" />
        <SkeletonBlock className="h-24" />
      </div>
      <SkeletonBlock className="h-56 w-full rounded-2xl" />
    </div>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-[#0F172A] sm:text-2xl">
          {title}
        </h1>
        {subtitle && <p className="mt-0.5 text-xs text-[#64748B] sm:text-sm">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}
