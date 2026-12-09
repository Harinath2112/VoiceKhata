import {
  ArrowDownLeft,
  ArrowUpRight,
  Mic,
  RefreshCw,
  UserPlus,
  Users,
  Wallet,
} from 'lucide-react';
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
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
  onNavigate: (tab: R3Tab) => void;
  onSelectCustomer: (customerId: number) => void;
}

export function R3DashboardTab({
  summary,
  loading,
  error,
  onRefresh,
  onNavigate,
  onSelectCustomer,
}: Props) {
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
        title={summary?.shop_name ?? 'Shop Dashboard'}
        subtitle={
          summary?.shop_location
            ? `${summary.shop_location} • ${summary.timezone}`
            : summary?.timezone ?? 'Asia/Kolkata'
        }
        actions={
          <>
            {summary?.role && <RoleBadge role={summary.role} />}
            <Button type="button" variant="outline" size="sm" onClick={onRefresh}>
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
              Refresh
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
              Total Outstanding Receivable
            </div>
            <div className="mt-3 text-3xl font-bold tracking-tight tabular-nums sm:text-4xl">
              {summary?.total_outstanding_display ?? '₹0'}
            </div>
            <p className="mt-1.5 text-xs text-emerald-100/90">
              {summary?.customers_with_dues_count ?? 0} customer(s) with pending dues •{' '}
              {summary?.transactions_today_count ?? 0} transaction(s) today
            </p>
          </div>

          <div className="flex flex-wrap gap-2.5">
            <Button
              type="button"
              variant="heroPrimary"
              size="md"
              onClick={() => onNavigate('voice')}
            >
              <Mic className="h-4 w-4 text-[#064E3B]" aria-hidden="true" />
              Speak Entry
            </Button>
            <Button
              type="button"
              variant="heroOutline"
              size="md"
              onClick={() => onNavigate('customers')}
            >
              <UserPlus className="h-4 w-4 text-white" aria-hidden="true" />
              Customers
            </Button>
          </div>
        </div>
      </div>

      {/* Supporting Summary Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <SummaryCard
          label="Credit Given Today"
          value={summary?.total_credit_today_display ?? '₹0'}
          subtext="Udhaar added today"
          tone="amber"
          icon={<ArrowUpRight className="h-4 w-4" />}
        />
        <SummaryCard
          label="Collected Today"
          value={summary?.total_payments_today_display ?? '₹0'}
          subtext="Repayments received today"
          tone="emerald"
          icon={<ArrowDownLeft className="h-4 w-4" />}
        />
        <SummaryCard
          label="Active Customers"
          value={summary?.customers_count ?? 0}
          subtext={`${summary?.customers_with_dues_count ?? 0} with dues`}
          tone="slate"
          icon={<Users className="h-4 w-4" />}
        />
      </div>

      {summary && summary.customers_count === 0 ? (
        <EmptyState
          icon={<Users className="h-6 w-6" />}
          title="Your shop khata is ready"
          description="Add your first customer or open the Voice Assistant to start recording credit and repayments."
          action={
            <div className="flex flex-wrap justify-center gap-2.5">
              <Button type="button" onClick={() => onNavigate('customers')}>
                <UserPlus className="h-4 w-4" />
                Add First Customer
              </Button>
              <Button type="button" variant="outline" onClick={() => onNavigate('voice')}>
                <Mic className="h-4 w-4" />
                Open Voice Assistant
              </Button>
            </div>
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <Card className="p-5">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#0F172A]">Top Pending Dues</h2>
              <button
                type="button"
                onClick={() => onNavigate('customers')}
                className="text-xs font-bold text-[#059669] hover:underline"
              >
                View all →
              </button>
            </div>
            {!summary || summary.top_dues.length === 0 ? (
              <p className="py-6 text-center text-xs text-[#64748B]">
                No pending customer dues in this shop.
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
                        <div className="text-[11px] text-[#64748B]">{c.phone || 'No phone'}</div>
                      </div>
                    </div>
                    <span className="shrink-0 text-sm font-bold text-amber-700 tabular-nums">
                      {c.balance_display}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card className="p-5">
            <h2 className="mb-3 text-sm font-semibold text-[#0F172A]">Recent Activity</h2>
            {!summary || summary.recent_transactions.length === 0 ? (
              <p className="py-6 text-center text-xs text-[#64748B]">
                No transactions recorded yet for this shop.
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
