import { useState } from 'react';
import {
  ArrowDownLeft,
  ArrowRight,
  ArrowUpRight,
  BellRing,
  Check,
  Edit2,
  HandCoins,
  Mic,
  Search,
  Sparkles,
  Store,
  UserPlus,
  Users,
  Wallet,
  X,
} from 'lucide-react';
import type {
  CustomerOut,
  DashboardSummary,
  SupportedLanguage,
  VoiceState,
} from '../types/api';
import { LANGUAGE_OPTIONS, formatRelativeDateTime } from '../utils/format';
import { VoiceStatusBadge } from './VoiceStatusBadge';

interface DashboardViewProps {
  dashboard: DashboardSummary | null;
  customers: CustomerOut[];
  loading: boolean;
  error: string | null;
  language: SupportedLanguage;
  voiceState: VoiceState;
  onLanguageChange: (lang: SupportedLanguage) => void;
  onSaveShopName: (name: string) => Promise<void>;
  onStartVoiceEntry: () => void;
  onTrySampleVoice: (sampleText: string) => Promise<void>;
  onOpenManualEntry: () => void;
  onOpenAddCustomer: () => void;
  onQuickSettleCustomer: (customer: CustomerOut) => void;
  onSelectCustomer: (customerId: number) => void;
  onGoToReminders: () => void;
  onRetryLoad: () => void;
}

type ActivityFilter = 'ALL' | 'CREDIT' | 'PAYMENT' | 'VOICE';

function getInitials(name: string): string {
  const parts = name.trim().split(/\s+/);
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export function DashboardView({
  dashboard,
  customers,
  loading,
  error,
  language,
  voiceState,
  onLanguageChange,
  onSaveShopName,
  onStartVoiceEntry,
  onTrySampleVoice,
  onOpenManualEntry,
  onOpenAddCustomer,
  onQuickSettleCustomer,
  onSelectCustomer,
  onGoToReminders,
  onRetryLoad,
}: DashboardViewProps) {
  const [editingShop, setEditingShop] = useState(false);
  const [shopInput, setShopInput] = useState('');
  const [savingShop, setSavingShop] = useState(false);
  const [shopError, setShopError] = useState<string | null>(null);
  const [activityFilter, setActivityFilter] = useState<ActivityFilter>('ALL');
  const [quickSearch, setQuickSearch] = useState('');

  if (loading && !dashboard) {
    return (
      <div className="space-y-4">
        <div className="h-44 animate-pulse rounded-3xl bg-stone-200" />
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="h-28 animate-pulse rounded-2xl bg-stone-200" />
          <div className="h-28 animate-pulse rounded-2xl bg-stone-200" />
          <div className="h-28 animate-pulse rounded-2xl bg-stone-200" />
          <div className="h-28 animate-pulse rounded-2xl bg-stone-200" />
        </div>
        <div className="h-48 animate-pulse rounded-2xl bg-stone-200" />
      </div>
    );
  }

  if (error && !dashboard) {
    return (
      <div className="rounded-2xl border border-red-300 bg-red-50 p-6 text-center">
        <p className="text-sm font-semibold text-red-900">{error}</p>
        <button
          type="button"
          onClick={onRetryLoad}
          className="mt-4 min-h-[48px] rounded-xl bg-red-700 px-5 text-sm font-bold text-white hover:bg-red-800"
        >
          Retry Loading Dashboard
        </button>
      </div>
    );
  }

  if (!dashboard) return null;

  const startShopEdit = () => {
    setShopInput(dashboard.shop_name);
    setShopError(null);
    setEditingShop(true);
  };

  const handleSaveShop = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!shopInput.trim()) return;
    setSavingShop(true);
    setShopError(null);
    try {
      await onSaveShopName(shopInput.trim());
      setEditingShop(false);
    } catch {
      setShopError('Could not save shop name. Please try again.');
    } finally {
      setSavingShop(false);
    }
  };

  const currentLang =
    LANGUAGE_OPTIONS.find((opt) => opt.code === language) ?? LANGUAGE_OPTIONS[0];

  // Visual collection ratio using integer paise math
  const totalCredit = dashboard.total_credit_issued_paise;
  const totalCollected = dashboard.total_payments_collected_paise;
  const collectionPercent =
    totalCredit > 0 ? Math.min(100, Math.round((totalCollected * 100) / totalCredit)) : 0;

  const filteredActivity = dashboard.recent_transactions.filter((tx) => {
    if (activityFilter === 'CREDIT') return tx.tx_type === 'CREDIT';
    if (activityFilter === 'PAYMENT') return tx.tx_type === 'PAYMENT';
    if (activityFilter === 'VOICE') return tx.source === 'voice';
    return true;
  });

  const quickSearchNorm = quickSearch.trim().toLowerCase();
  const quickMatches = quickSearchNorm
    ? customers
        .filter(
          (c) =>
            c.name.toLowerCase().includes(quickSearchNorm) ||
            (c.phone ?? '').toLowerCase().includes(quickSearchNorm),
        )
        .slice(0, 4)
    : [];

  return (
    <div className="space-y-4">
      {/* Interactive Shop & Voice Hero Card */}
      <section className="relative overflow-hidden rounded-3xl bg-gradient-to-br from-emerald-800 via-emerald-900 to-teal-950 p-5 text-white shadow-lg sm:p-6">
        <div className="pointer-events-none absolute -right-10 -top-10 h-40 w-40 rounded-full bg-amber-400/15 blur-2xl" />
        <div className="pointer-events-none absolute -bottom-12 -left-10 h-40 w-40 rounded-full bg-emerald-400/15 blur-2xl" />

        <div className="relative flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-emerald-200">
              <Store className="h-4 w-4 text-amber-300" />
              <span>VoiceKhata Merchant Hub</span>
            </div>

            {editingShop ? (
              <form onSubmit={handleSaveShop} className="mt-2 space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={shopInput}
                    onChange={(e) => setShopInput(e.target.value)}
                    className="min-h-[44px] flex-1 rounded-xl border border-emerald-400 bg-white px-3 text-base font-bold text-stone-900"
                    aria-label="Shop Name"
                  />
                  <button
                    type="submit"
                    disabled={savingShop || !shopInput.trim()}
                    className="inline-flex min-h-[44px] items-center gap-1 rounded-xl bg-amber-400 px-3.5 text-xs font-bold text-stone-950 hover:bg-amber-300"
                  >
                    <Check className="h-4 w-4" />
                    <span>{savingShop ? 'Saving...' : 'Save'}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditingShop(false)}
                    className="inline-flex min-h-[44px] items-center rounded-xl border border-emerald-500 px-3 text-xs font-semibold text-white hover:bg-emerald-700"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
                {shopError && <p className="text-xs text-rose-200">{shopError}</p>}
              </form>
            ) : (
              <div className="mt-1 flex items-center gap-2">
                <h2 className="truncate text-xl font-extrabold sm:text-2xl">
                  {dashboard.shop_name}
                </h2>
                <button
                  type="button"
                  onClick={startShopEdit}
                  aria-label="Edit shop name"
                  className="inline-flex min-h-[36px] min-w-[36px] items-center justify-center rounded-lg bg-white/10 text-emerald-100 hover:bg-white/20"
                >
                  <Edit2 className="h-4 w-4" />
                </button>
              </div>
            )}
          </div>

          <VoiceStatusBadge state={voiceState} />
        </div>

        {/* Language Quick Selector */}
        <div className="relative mt-4 flex flex-wrap items-center gap-2">
          {LANGUAGE_OPTIONS.map((opt) => (
            <button
              key={opt.code}
              type="button"
              onClick={() => onLanguageChange(opt.code)}
              className={`min-h-[38px] rounded-full px-3.5 text-xs font-bold transition ${
                language === opt.code
                  ? 'bg-amber-400 text-stone-950 shadow-sm'
                  : 'border border-emerald-600/70 bg-emerald-950/60 text-emerald-100 hover:bg-emerald-800'
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>

        {/* Primary Interactive Action Buttons */}
        <div className="relative mt-5 grid grid-cols-1 gap-2.5 sm:grid-cols-4">
          <button
            type="button"
            onClick={onStartVoiceEntry}
            className="flex min-h-[58px] items-center justify-center gap-3 rounded-2xl bg-white px-5 text-base font-extrabold text-emerald-950 shadow-md transition hover:scale-[1.01] hover:bg-amber-50 sm:col-span-2"
          >
            <span className="flex h-10 w-10 items-center justify-center rounded-full bg-rose-100 text-rose-600">
              <Mic className="h-5 w-5" />
            </span>
            <span>Speak Khata Entry</span>
          </button>

          <button
            type="button"
            onClick={onOpenAddCustomer}
            className="flex min-h-[54px] items-center justify-center gap-2 rounded-2xl border border-emerald-500/70 bg-emerald-800/70 px-4 text-sm font-bold text-white transition hover:bg-emerald-700"
          >
            <UserPlus className="h-4 w-4 text-amber-300" />
            <span>+ Add Customer</span>
          </button>

          <button
            type="button"
            onClick={onOpenManualEntry}
            className="flex min-h-[54px] items-center justify-center gap-2 rounded-2xl border border-emerald-500/70 bg-emerald-950/60 px-4 text-sm font-bold text-emerald-100 transition hover:bg-emerald-800"
          >
            <HandCoins className="h-4 w-4 text-emerald-300" />
            <span>Manual Entry</span>
          </button>
        </div>

        {/* 1-Tap Try Voice Samples */}
        <div className="relative mt-4 border-t border-emerald-700/60 pt-3">
          <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-emerald-200">
            <Sparkles className="h-3.5 w-3.5 text-amber-300" />
            <span>1-Tap Try Voice Command ({currentLang.nativeLabel})</span>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            {currentLang.samplePrompts.map((sample) => (
              <button
                key={sample}
                type="button"
                onClick={() => void onTrySampleVoice(sample)}
                className="min-h-[36px] rounded-full border border-emerald-600/80 bg-white/10 px-3 py-1 text-xs font-medium text-white backdrop-blur transition hover:bg-white/20"
              >
                “{sample}”
              </button>
            ))}
          </div>
        </div>
      </section>

      {/* High-Contrast KPI Grid */}
      <section className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="rounded-2xl border border-rose-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-semibold text-stone-600">
            <span>Pending Udhaar</span>
            <Wallet className="h-4 w-4 text-rose-600" />
          </div>
          <div className="mt-2 text-2xl font-extrabold text-rose-700">
            {dashboard.total_receivable_display}
          </div>
          <div className="mt-1 text-xs text-stone-500">
            {dashboard.customers_with_dues} customer{dashboard.customers_with_dues === 1 ? '' : 's'} owe
          </div>
        </div>

        <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-semibold text-stone-600">
            <span>Customers</span>
            <Users className="h-4 w-4 text-emerald-700" />
          </div>
          <div className="mt-2 text-2xl font-extrabold text-stone-900">
            {dashboard.total_customers}
          </div>
          <div className="mt-1 text-xs text-stone-500">Active accounts</div>
        </div>

        <div className="rounded-2xl border border-amber-200 bg-white p-4 shadow-sm">
          <div className="text-xs font-semibold text-stone-600">Today&apos;s Pulse</div>
          <div className="mt-2 text-2xl font-extrabold text-stone-900">
            {dashboard.today_transactions_count}{' '}
            <span className="text-xs font-semibold text-stone-500">entries</span>
          </div>
          <div className="mt-1 text-xs text-stone-600">
            <span className="font-semibold text-rose-700">+{dashboard.today_credit_display}</span>
            {' / '}
            <span className="font-semibold text-emerald-700">-{dashboard.today_payments_display}</span>
          </div>
        </div>

        <div className="rounded-2xl border border-emerald-200 bg-white p-4 shadow-sm">
          <div className="text-xs font-semibold text-stone-600">Total Collected</div>
          <div className="mt-2 text-2xl font-extrabold text-emerald-700">
            {dashboard.total_payments_collected_display}
          </div>
          <div className="mt-1 text-xs text-stone-500">
            Of {dashboard.total_credit_issued_display} credit
          </div>
        </div>
      </section>

      {/* Collection Health Bar & Quick Customer Jump */}
      <section className="grid gap-3 md:grid-cols-2">
        <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider text-stone-700">
              Credit Recovery Rate
            </h3>
            <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-extrabold text-emerald-800">
              {collectionPercent}% collected
            </span>
          </div>
          <div className="mt-3 h-3 w-full overflow-hidden rounded-full bg-rose-100">
            <div
              className="h-full rounded-full bg-gradient-to-r from-emerald-600 to-emerald-500 transition-all duration-500"
              style={{ width: `${collectionPercent}%` }}
            />
          </div>
          <div className="mt-2.5 flex items-center justify-between text-xs text-stone-600">
            <span>Collected: {dashboard.total_payments_collected_display}</span>
            <span>Pending: {dashboard.total_receivable_display}</span>
          </div>
        </div>

        {/* Quick Search & Monthly Reminder Shortcut */}
        <div className="flex flex-col justify-between gap-3 rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-stone-400" />
            <input
              type="search"
              value={quickSearch}
              onChange={(e) => setQuickSearch(e.target.value)}
              placeholder="Quick jump to customer passbook..."
              aria-label="Quick search customers"
              className="min-h-[44px] w-full rounded-xl border border-stone-300 bg-stone-50 pl-9 pr-3 text-sm focus:border-emerald-700 focus:bg-white focus:outline-none"
            />
          </div>

          {quickMatches.length > 0 ? (
            <div className="flex flex-wrap gap-2">
              {quickMatches.map((cust) => (
                <button
                  key={cust.id}
                  type="button"
                  onClick={() => onSelectCustomer(cust.id)}
                  className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-3 text-xs font-bold text-emerald-950 hover:bg-emerald-100"
                >
                  <span>{cust.name}</span>
                  <span className="text-rose-700">{cust.balance_display}</span>
                </button>
              ))}
            </div>
          ) : (
            <button
              type="button"
              onClick={onGoToReminders}
              className="flex min-h-[44px] items-center justify-between rounded-xl border border-amber-300 bg-amber-50 px-3.5 text-left text-xs font-bold text-amber-950 hover:bg-amber-100"
            >
              <span className="flex items-center gap-2">
                <BellRing className="h-4 w-4 text-amber-700" />
                <span>
                  Preview monthly reminders for {dashboard.customers_with_dues} due customer
                  {dashboard.customers_with_dues === 1 ? '' : 's'}
                </span>
              </span>
              <ArrowRight className="h-4 w-4 text-amber-700" />
            </button>
          )}
        </div>
      </section>

      {/* Top Debtors & Filterable Recent Activity */}
      <div className="grid gap-4 lg:grid-cols-2">
        {/* Top Debtors with 1-Tap Settle */}
        <section className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold uppercase tracking-wider text-stone-700">
              Highest Pending Dues
            </h3>
            <span className="text-xs font-medium text-stone-500">Tap Settle to record payment</span>
          </div>

          {dashboard.top_debtors.length === 0 ? (
            <p className="mt-4 rounded-xl bg-stone-50 p-5 text-center text-sm text-stone-500">
              All customer balances are settled!
            </p>
          ) : (
            <div className="mt-3 space-y-2.5">
              {dashboard.top_debtors.map((cust) => (
                <div
                  key={cust.id}
                  className="flex items-center justify-between gap-2 rounded-xl border border-stone-200 bg-stone-50 p-3 transition hover:border-emerald-400"
                >
                  <button
                    type="button"
                    onClick={() => onSelectCustomer(cust.id)}
                    className="flex min-w-0 flex-1 items-center gap-3 text-left"
                  >
                    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-xs font-extrabold text-emerald-800">
                      {getInitials(cust.name)}
                    </span>
                    <div className="min-w-0">
                      <div className="truncate font-bold text-stone-900">{cust.name}</div>
                      <div className="text-xs text-stone-500">
                        {cust.phone ?? 'No phone'} • {cust.preferred_language}
                      </div>
                    </div>
                  </button>

                  <div className="flex items-center gap-2">
                    <div className="text-right">
                      <div className="text-sm font-extrabold text-rose-700">
                        {cust.balance_display}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => onQuickSettleCustomer(cust)}
                      className="min-h-[40px] rounded-xl bg-emerald-700 px-3 text-xs font-bold text-white hover:bg-emerald-800"
                    >
                      Settle
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Filterable Recent Activity */}
        <section className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold uppercase tracking-wider text-stone-700">
              Recent Khata Activity
            </h3>
            <div className="flex flex-wrap gap-1">
              {(
                [
                  { id: 'ALL', label: 'All' },
                  { id: 'CREDIT', label: 'Credit +' },
                  { id: 'PAYMENT', label: 'Paid -' },
                  { id: 'VOICE', label: 'Voice' },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActivityFilter(tab.id)}
                  className={`min-h-[32px] rounded-lg px-2.5 text-[11px] font-bold transition ${
                    activityFilter === tab.id
                      ? 'bg-stone-900 text-white'
                      : 'bg-stone-100 text-stone-600 hover:bg-stone-200'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {filteredActivity.length === 0 ? (
            <p className="mt-4 rounded-xl bg-stone-50 p-5 text-center text-sm text-stone-500">
              No matching transactions in recent activity.
            </p>
          ) : (
            <div className="mt-3 space-y-2">
              {filteredActivity.map((tx) => {
                const isCredit = tx.tx_type === 'CREDIT';
                return (
                  <button
                    key={tx.id}
                    type="button"
                    onClick={() => onSelectCustomer(tx.customer_id)}
                    className="flex min-h-[56px] w-full items-center justify-between rounded-xl border border-stone-200 bg-white px-3.5 py-2.5 text-left hover:border-stone-400"
                  >
                    <div className="flex items-center gap-3">
                      <span
                        className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full ${
                          isCredit
                            ? 'bg-rose-100 text-rose-700'
                            : 'bg-emerald-100 text-emerald-700'
                        }`}
                      >
                        {isCredit ? (
                          <ArrowUpRight className="h-4 w-4" />
                        ) : (
                          <ArrowDownLeft className="h-4 w-4" />
                        )}
                      </span>
                      <div>
                        <div className="flex items-center gap-1.5 text-sm font-bold text-stone-900">
                          <span>{tx.customer_name}</span>
                          <span className="rounded bg-stone-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-stone-600">
                            {tx.source}
                          </span>
                        </div>
                        <div className="text-xs text-stone-500">
                          {tx.note || (isCredit ? 'Credit added' : 'Payment received')} •{' '}
                          {formatRelativeDateTime(tx.created_at)}
                        </div>
                      </div>
                    </div>

                    <div className="text-right">
                      <div
                        className={`text-sm font-extrabold ${
                          isCredit ? 'text-rose-700' : 'text-emerald-700'
                        }`}
                      >
                        {isCredit ? '+' : '-'}
                        {tx.amount_display}
                      </div>
                      <div className="text-[11px] text-stone-500">
                        Bal: {tx.balance_after_display}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
