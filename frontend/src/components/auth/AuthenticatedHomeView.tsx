import { useEffect, useState } from 'react';
import { BellRing, BookOpen, LogOut, MapPin, ShieldCheck, Store, Users, Wallet } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { authApi, AuthApiError } from '../../services/authApi';
import type { EmptyShopSummaryOut } from '../../types/auth';

export function AuthenticatedHomeView() {
  const { accessToken, user, shops, activeShop, logout, selectShop } = useAuth();
  const [summary, setSummary] = useState<EmptyShopSummaryOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    if (!accessToken) return;
    let active = true;
    setLoading(true);
    setError(null);
    authApi
      .getR3ShopSummary(accessToken)
      .then((res) => {
        if (active) setSummary(res);
      })
      .catch((err) => {
        if (active) {
          setError(err instanceof AuthApiError ? err.detail : 'Unable to load shop summary.');
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [accessToken, activeShop?.id]);

  return (
    <div className="min-h-screen bg-stone-50 text-stone-900">
      <header className="sticky top-0 z-30 border-b border-stone-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-800 font-black text-white">
              VK
            </div>
            <div>
              <div className="text-base font-extrabold text-stone-900">VoiceKhata</div>
              <div className="text-[11px] font-medium text-stone-500">
                {activeShop?.name ?? 'Authenticated Shop'}
              </div>
            </div>
          </div>

          <div className="relative">
            <button
              type="button"
              onClick={() => setMenuOpen((prev) => !prev)}
              aria-expanded={menuOpen}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-xl border border-stone-300 bg-stone-50 px-3 text-xs font-bold text-stone-800 hover:bg-stone-100"
            >
              <span>{user?.masked_phone}</span>
              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-extrabold text-emerald-800">
                {activeShop?.role ?? 'USER'}
              </span>
            </button>

            {menuOpen && (
              <div className="absolute right-0 mt-2 w-60 rounded-2xl border border-stone-200 bg-white p-2 shadow-xl">
                <div className="border-b border-stone-100 px-3 py-2 text-xs">
                  <div className="font-bold text-stone-900">{user?.display_name}</div>
                  <div className="text-stone-500">{user?.masked_phone}</div>
                </div>
                {shops.length > 1 && (
                  <div className="border-b border-stone-100 py-1.5">
                    <div className="px-3 py-1 text-[10px] font-bold uppercase tracking-wider text-stone-400">
                      Switch Shop
                    </div>
                    {shops.map((s) => (
                      <button
                        key={s.id}
                        type="button"
                        onClick={() => {
                          setMenuOpen(false);
                          void selectShop(s.id);
                        }}
                        className={`w-full rounded-lg px-3 py-1.5 text-left text-xs font-semibold ${
                          s.id === activeShop?.id
                            ? 'bg-emerald-50 text-emerald-800'
                            : 'text-stone-700 hover:bg-stone-50'
                        }`}
                      >
                        {s.name}
                      </button>
                    ))}
                  </div>
                )}
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    void logout();
                  }}
                  className="mt-1 flex w-full items-center gap-2 rounded-xl px-3 py-2 text-xs font-bold text-red-700 hover:bg-red-50"
                >
                  <LogOut className="h-4 w-4" />
                  <span>Sign out</span>
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-4xl space-y-5 px-4 py-6">
        <section className="rounded-3xl bg-gradient-to-br from-emerald-900 via-emerald-800 to-teal-900 p-6 text-white shadow-lg">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-emerald-200">
                <Store className="h-4 w-4 text-amber-300" />
                <span>Verified Shop Account</span>
              </div>
              <h1 className="mt-1 text-2xl font-extrabold">{summary?.shop_name ?? activeShop?.name}</h1>
              <p className="mt-1 inline-flex items-center gap-1 text-xs text-emerald-100">
                <MapPin className="h-3.5 w-3.5" />
                <span>{summary?.location ?? activeShop?.location}</span>
              </p>
            </div>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white/15 px-3 py-1.5 text-xs font-bold text-amber-200">
              <ShieldCheck className="h-4 w-4" />
              <span>Language: {summary?.default_language ?? activeShop?.default_language}</span>
            </span>
          </div>
        </section>

        {error && (
          <div role="alert" className="rounded-2xl border border-red-200 bg-red-50 p-4 text-sm font-semibold text-red-800">
            {error}
          </div>
        )}

        {loading && !summary ? (
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="h-28 animate-pulse rounded-2xl bg-stone-200" />
            <div className="h-28 animate-pulse rounded-2xl bg-stone-200" />
            <div className="h-28 animate-pulse rounded-2xl bg-stone-200" />
            <div className="h-28 animate-pulse rounded-2xl bg-stone-200" />
          </div>
        ) : (
          summary && (
            <>
              <section className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                  <div className="flex items-center justify-between text-xs font-semibold text-stone-600">
                    <span>Outstanding</span>
                    <Wallet className="h-4 w-4 text-emerald-700" />
                  </div>
                  <div className="mt-2 text-2xl font-extrabold tabular-nums text-stone-900">
                    {summary.total_outstanding_display}
                  </div>
                  <div className="mt-1 text-xs text-stone-500">Clean starting balance</div>
                </div>

                <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                  <div className="flex items-center justify-between text-xs font-semibold text-stone-600">
                    <span>Customers</span>
                    <Users className="h-4 w-4 text-emerald-700" />
                  </div>
                  <div className="mt-2 text-2xl font-extrabold tabular-nums text-stone-900">
                    {summary.total_customers}
                  </div>
                  <div className="mt-1 text-xs text-stone-500">No demo records</div>
                </div>

                <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                  <div className="flex items-center justify-between text-xs font-semibold text-stone-600">
                    <span>Transactions</span>
                    <BookOpen className="h-4 w-4 text-emerald-700" />
                  </div>
                  <div className="mt-2 text-2xl font-extrabold tabular-nums text-stone-900">
                    {summary.total_transactions}
                  </div>
                  <div className="mt-1 text-xs text-stone-500">
                    {summary.total_credit_display} / {summary.total_repayments_display}
                  </div>
                </div>

                <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                  <div className="flex items-center justify-between text-xs font-semibold text-stone-600">
                    <span>Reminders</span>
                    <BellRing className="h-4 w-4 text-emerald-700" />
                  </div>
                  <div className="mt-2 text-2xl font-extrabold tabular-nums text-stone-900">
                    {summary.total_reminders}
                  </div>
                  <div className="mt-1 text-xs text-stone-500">0 scheduled</div>
                </div>
              </section>

              <section className="rounded-2xl border border-emerald-200 bg-emerald-50/70 p-5 text-sm text-emerald-950">
                <h2 className="font-extrabold">Your shop is ready and isolated</h2>
                <p className="mt-1 text-xs leading-relaxed text-emerald-900">
                  Phase 3 authentication and empty-shop isolation are active. Multi-shop customer
                  ledgers, employee permissions, and the full Round 3 design system will be enabled
                  in Phases 4–6.
                </p>
              </section>
            </>
          )
        )}
      </main>
    </div>
  );
}
