import {
  ArrowDownLeft,
  ArrowUpRight,
  BarChart3,
  BellRing,
  Mic,
  RefreshCw,
  UserPlus,
  Users,
  Wallet,
} from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import type { R3DashboardSummary, R3Tab } from '../../types/r3';
import { Avatar } from '../ui/Avatar';
import { Button } from '../ui/Button';
import { Card, SummaryCard } from '../ui/Card';
import {
  EmptyState,
  ErrorState,
  PageHeader,
  SkeletonBlock,
} from '../ui/FeedbackStates';
import { RoleBadge } from '../ui/StatusBadge';
import { TransactionItem } from '../ui/TransactionItem';

interface Props {
  summary: R3DashboardSummary | null;
  userRole?: string;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
  onNavigate: (tab: R3Tab) => void;
  onSelectCustomer: (customerId: number) => void;
}

export function R3DashboardTab({
  summary,
  userRole,
  loading,
  error,
  onRefresh,
  onNavigate,
  onSelectCustomer,
}: Props) {
  const { t, formatCurrency } = useTranslation();
  const effectiveRole = userRole ?? summary?.role;

  if (loading && !summary) {
    return (
      <div className="space-y-5">
        <SkeletonBlock className="h-36 w-full rounded-3xl" />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <SkeletonBlock className="h-24" />
          <SkeletonBlock className="h-24" />
          <SkeletonBlock className="h-24" />
        </div>
      </div>
    );
  }

  if (error && !summary) {
    return <ErrorState message={error} onRetry={onRefresh} />;
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={summary?.shop_name ?? t('dashboard.title')}
        subtitle={
          summary?.shop_location
            ? `${summary.shop_location} • ${summary.timezone}`
            : summary?.timezone ?? 'Asia/Kolkata'
        }
        actions={
          <>
            {effectiveRole && <RoleBadge role={effectiveRole} />}
            <Button type="button" variant="outline" size="sm" onClick={onRefresh}>
              <RefreshCw
                className={`h-3.5 w-3.5 ${loading ? 'animate-spin motion-reduce:animate-none' : ''}`}
                aria-hidden="true"
              />
              {t('common.refresh')}
            </Button>
          </>
        }
      />

      {error && <ErrorState message={error} onRetry={onRefresh} />}

      {/* Outstanding Balance Hero Card */}
      <div className="relative overflow-hidden rounded-3xl bg-gradient-to-br from-[#064E3B] via-[#065F46] to-[#047857] p-6 text-white shadow-vk-elevated">
        <div className="pointer-events-none absolute -right-12 -top-12 h-44 w-44 rounded-full bg-[#D1FAE5]/15 blur-2xl" />
        <div className="relative z-10 flex flex-col justify-between gap-5 sm:flex-row sm:items-end">
          <div>
            <div className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1 text-[11px] font-bold text-[#D1FAE5]">
              <Wallet className="h-3.5 w-3.5" />
              {t('dashboard.totalOutstanding')}
            </div>
            <div className="mt-3 text-3xl font-bold tracking-tight tabular-nums sm:text-4xl">
              {formatCurrency(summary?.total_outstanding_paise ?? 0)}
            </div>
            <div className="mt-2.5 flex flex-wrap gap-2 text-xs text-emerald-50">
              <span className="rounded-xl border border-white/15 bg-white/10 px-2.5 py-1 font-medium">
                {t('dashboard.customersWithDues', { count: summary?.customers_with_dues_count ?? 0 })}
              </span>
              <span className="rounded-xl border border-white/15 bg-white/10 px-2.5 py-1 font-medium">
                {t('dashboard.txToday', { count: summary?.transactions_today_count ?? 0 })}
              </span>
            </div>
          </div>

          <div className="flex flex-wrap gap-2.5">
            <Button
              type="button"
              variant="heroPrimary"
              size="md"
              onClick={() => onNavigate('voice')}
            >
              <Mic className="h-4 w-4 text-[#064E3B]" aria-hidden="true" />
              {t('dashboard.speakEntry')}
            </Button>
            <Button
              type="button"
              variant="heroOutline"
              size="md"
              onClick={() => onNavigate('customers')}
            >
              <UserPlus className="h-4 w-4 text-white" aria-hidden="true" />
              {t('dashboard.customersBtn')}
            </Button>
          </div>
        </div>
      </div>

      {/* Supporting Summary Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <SummaryCard
          label={t('dashboard.creditToday')}
          value={formatCurrency(summary?.total_credit_today_paise ?? 0)}
          subtext={t('dashboard.creditTodaySub')}
          tone="amber"
          icon={<ArrowUpRight className="h-4 w-4" />}
        />
        <SummaryCard
          label={t('dashboard.collectedToday')}
          value={formatCurrency(summary?.total_payments_today_paise ?? 0)}
          subtext={t('dashboard.collectedTodaySub')}
          tone="emerald"
          icon={<ArrowDownLeft className="h-4 w-4" />}
        />
        <SummaryCard
          label={t('dashboard.activeCustomers')}
          value={summary?.customers_count ?? 0}
          subtext={t('dashboard.withDuesSub', { count: summary?.customers_with_dues_count ?? 0 })}
          tone="slate"
          icon={<Users className="h-4 w-4" />}
        />
      </div>

      {/* Role-Aware Quick Actions */}
      <div
        className={`grid grid-cols-2 gap-2.5 ${
          effectiveRole === 'OWNER' ? 'sm:grid-cols-4' : 'sm:grid-cols-2'
        }`}
      >
        <button
          type="button"
          onClick={() => onNavigate('voice')}
          className="flex min-h-[48px] items-center gap-2.5 rounded-2xl border border-emerald-200 bg-[#D1FAE5]/45 px-3.5 py-2.5 text-left text-xs font-semibold text-[#064E3B] transition hover:bg-[#D1FAE5]/80"
        >
          <Mic className="h-4 w-4 shrink-0 text-[#059669]" aria-hidden="true" />
          <span className="truncate">{t('dashboard.speakEntry')}</span>
        </button>
        <button
          type="button"
          onClick={() => onNavigate('customers')}
          className="flex min-h-[48px] items-center gap-2.5 rounded-2xl border border-slate-200 bg-white px-3.5 py-2.5 text-left text-xs font-semibold text-[#0F172A] shadow-sm transition hover:bg-slate-50"
        >
          <Users className="h-4 w-4 shrink-0 text-[#064E3B]" aria-hidden="true" />
          <span className="truncate">{t('dashboard.customersBtn')}</span>
        </button>
        {effectiveRole === 'OWNER' && (
          <>
            <button
              type="button"
              onClick={() => onNavigate('reports')}
              className="flex min-h-[48px] items-center gap-2.5 rounded-2xl border border-slate-200 bg-white px-3.5 py-2.5 text-left text-xs font-semibold text-[#0F172A] shadow-sm transition hover:bg-slate-50"
            >
              <BarChart3 className="h-4 w-4 shrink-0 text-[#059669]" aria-hidden="true" />
              <span className="truncate">{t('nav.reports')}</span>
            </button>
            <button
              type="button"
              onClick={() => onNavigate('reminders')}
              className="flex min-h-[48px] items-center gap-2.5 rounded-2xl border border-slate-200 bg-white px-3.5 py-2.5 text-left text-xs font-semibold text-[#0F172A] shadow-sm transition hover:bg-slate-50"
            >
              <BellRing className="h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
              <span className="truncate">{t('nav.reminders')}</span>
            </button>
          </>
        )}
      </div>

      {summary && summary.customers_count === 0 ? (
        <EmptyState
          icon={<Users className="h-6 w-6" />}
          title={t('dashboard.emptyTitle')}
          description={t('dashboard.emptyDesc')}
          action={
            <div className="flex flex-wrap justify-center gap-2.5">
              <Button type="button" onClick={() => onNavigate('customers')}>
                <UserPlus className="h-4 w-4" />
                {t('dashboard.addFirstCustomer')}
              </Button>
              <Button type="button" variant="outline" onClick={() => onNavigate('voice')}>
                <Mic className="h-4 w-4" />
                {t('dashboard.speakEntry')}
              </Button>
            </div>
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <Card className="p-5">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#0F172A]">{t('dashboard.topPendingDues')}</h2>
              <button
                type="button"
                onClick={() => onNavigate('customers')}
                className="text-xs font-bold text-[#059669] hover:underline"
              >
                {t('dashboard.viewAll')} →
              </button>
            </div>
            {!summary || summary.top_dues.length === 0 ? (
              <p className="py-6 text-center text-xs text-[#475569]">
                {t('dashboard.noPendingDues')}
              </p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {summary.top_dues.map((c) => (
                  <li key={c.id} className="flex items-center justify-between gap-3 py-3">
                    <div className="flex min-w-0 items-center gap-3">
                      <Avatar name={c.name} size="sm" />
                      <div className="min-w-0">
                        <button
                          type="button"
                          onClick={() => onSelectCustomer(c.id)}
                          className="truncate text-left text-sm font-bold text-[#0F172A] hover:text-[#059669]"
                        >
                          {c.name}
                        </button>
                        <div className="text-[11px] text-[#475569]">{c.phone || '—'}</div>
                      </div>
                    </div>
                    <span className="shrink-0 text-sm font-bold text-amber-700 tabular-nums">
                      {formatCurrency(c.balance_paise)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card className="p-5">
            <h2 className="mb-3 text-sm font-semibold text-[#0F172A]">{t('dashboard.recentActivity')}</h2>
            {!summary || summary.recent_transactions.length === 0 ? (
              <p className="py-6 text-center text-xs text-[#475569]">
                {t('dashboard.noRecentTx')}
              </p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {summary.recent_transactions.map((tx) => (
                  <TransactionItem
                    key={tx.id}
                    tx={tx}
                    onSelectCustomer={onSelectCustomer}
                  />
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
    </div>
  );
}
