import { ArrowDownLeft, ArrowUpRight, Mic, RefreshCw, Users, Wallet } from 'lucide-react';
import type { R3DashboardSummary, R3Tab } from '../../types/r3';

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
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-extrabold text-stone-900">
            {summary?.shop_name ?? 'Shop Dashboard'}
          </h1>
          <p className="text-xs text-stone-500">
            {summary?.shop_location ? `${summary.shop_location} • ` : ''}
            {summary?.role ?? 'MEMBER'} • Context v{summary?.shop_context_version ?? 1}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl border border-stone-300 bg-white px-3 text-xs font-bold text-stone-700 hover:bg-stone-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <button
            type="button"
            onClick={() => onNavigate('voice')}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-emerald-800 px-3.5 text-xs font-bold text-white hover:bg-emerald-900"
          >
            <Mic className="h-3.5 w-3.5" />
            Voice Entry
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-800">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>Total Outstanding</span>
            <Wallet className="h-4 w-4 text-emerald-700" />
          </div>
          <div className="mt-2 text-2xl font-black text-stone-900">
            {summary?.total_outstanding_display ?? '₹0'}
          </div>
          <div className="mt-1 text-[11px] text-stone-500">
            {summary?.customers_with_dues_count ?? 0} customers with dues
          </div>
        </div>

        <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>Credit Today</span>
            <ArrowUpRight className="h-4 w-4 text-amber-600" />
          </div>
          <div className="mt-2 text-2xl font-black text-amber-700">
            {summary?.total_credit_today_display ?? '₹0'}
          </div>
          <div className="mt-1 text-[11px] text-stone-500">Shop timezone: {summary?.timezone ?? 'Asia/Kolkata'}</div>
        </div>

        <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>Collected Today</span>
            <ArrowDownLeft className="h-4 w-4 text-emerald-600" />
          </div>
          <div className="mt-2 text-2xl font-black text-emerald-700">
            {summary?.total_payments_today_display ?? '₹0'}
          </div>
          <div className="mt-1 text-[11px] text-stone-500">
            {summary?.transactions_today_count ?? 0} transactions today
          </div>
        </div>

        <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>Active Customers</span>
            <Users className="h-4 w-4 text-stone-600" />
          </div>
          <div className="mt-2 text-2xl font-black text-stone-900">
            {summary?.customers_count ?? 0}
          </div>
          <button
            type="button"
            onClick={() => onNavigate('customers')}
            className="mt-1 text-[11px] font-bold text-emerald-700 hover:underline"
          >
            Manage customers →
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-extrabold text-stone-900">Top Pending Dues</h2>
            <button
              type="button"
              onClick={() => onNavigate('customers')}
              className="text-xs font-bold text-emerald-700 hover:underline"
            >
              View all
            </button>
          </div>
          {!summary || summary.top_dues.length === 0 ? (
            <p className="py-6 text-center text-xs text-stone-500">
              No pending dues in this shop yet.
            </p>
          ) : (
            <ul className="divide-y divide-stone-100">
              {summary.top_dues.map((c) => (
                <li key={c.id} className="flex items-center justify-between py-2.5">
                  <div>
                    <button
                      type="button"
                      onClick={() => onSelectCustomer(c.id)}
                      className="text-left text-sm font-bold text-stone-900 hover:text-emerald-700"
                    >
                      {c.name}
                    </button>
                    <div className="text-[11px] text-stone-500">{c.phone || 'No phone'}</div>
                  </div>
                  <span className="text-sm font-black text-amber-700">{c.balance_display}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
          <h2 className="mb-3 text-sm font-extrabold text-stone-900">Recent Transactions</h2>
          {!summary || summary.recent_transactions.length === 0 ? (
            <p className="py-6 text-center text-xs text-stone-500">
              No transactions recorded yet for this shop.
            </p>
          ) : (
            <ul className="divide-y divide-stone-100">
              {summary.recent_transactions.map((tx) => (
                <li key={tx.id} className="flex items-center justify-between py-2.5">
                  <div>
                    <div className="text-sm font-bold text-stone-900">{tx.customer_name}</div>
                    <div className="text-[11px] text-stone-500">
                      {tx.tx_type} • {tx.source}
                      {tx.created_by_name ? ` • By ${tx.created_by_name}` : ''}
                      {tx.note ? ` • ${tx.note}` : ''}
                    </div>
                  </div>
                  <span
                    className={`text-sm font-black ${
                      tx.tx_type === 'PAYMENT' ? 'text-emerald-700' : 'text-amber-700'
                    }`}
                  >
                    {tx.tx_type === 'PAYMENT' ? '-' : '+'}
                    {tx.amount_display}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
