import { useCallback, useEffect, useState } from 'react';
import {
  BellRing,
  LayoutDashboard,
  LogOut,
  Mic,
  Settings,
  Users,
  UsersRound,
} from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { isMatchingShopContext, R3ApiError, r3Api } from '../../services/r3Api';
import type { R3DashboardSummary, R3Tab, R3UserInvitation } from '../../types/r3';
import { R3CustomersTab } from '../r3/R3CustomersTab';
import { R3DashboardTab } from '../r3/R3DashboardTab';
import { R3RemindersTab } from '../r3/R3RemindersTab';
import { R3SettingsTab } from '../r3/R3SettingsTab';
import { R3TeamTab } from '../r3/R3TeamTab';
import { R3VoiceTab } from '../r3/R3VoiceTab';

export function AuthenticatedHomeView() {
  const {
    accessToken,
    user,
    shops,
    activeShop,
    shopContextVersion,
    logout,
    selectShop,
  } = useAuth();
  const [activeTab, setActiveTab] = useState<R3Tab>('dashboard');
  const [selectedCustomerId, setSelectedCustomerId] = useState<number | null>(null);
  const [summary, setSummary] = useState<R3DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [pendingInvites, setPendingInvites] = useState<R3UserInvitation[]>([]);
  const [acceptingInviteId, setAcceptingInviteId] = useState<number | null>(null);

  const shopId = activeShop?.id ?? null;

  const loadDashboard = useCallback(
    async (signal?: AbortSignal) => {
      if (!accessToken || shopId == null) return;
      setLoading(true);
      setError(null);
      try {
        const res = await r3Api.getDashboard(accessToken, signal);
        if (signal?.aborted || !isMatchingShopContext(shopId, res.shop_id)) return;
        setSummary(res);
      } catch (err) {
        if (signal?.aborted) return;
        setError(err instanceof R3ApiError ? err.detail : 'Unable to load shop dashboard.');
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [accessToken, shopId],
  );

  // Clear previous shop state immediately on shop switch and abort stale requests
  useEffect(() => {
    setSummary(null);
    setSelectedCustomerId(null);
    setError(null);
    if (activeShop?.role !== 'OWNER' && (activeTab === 'reminders' || activeTab === 'team')) {
      setActiveTab('dashboard');
    }
    if (!accessToken || shopId == null) return;
    const controller = new AbortController();
    void loadDashboard(controller.signal);
    r3Api
      .getMyInvitations(accessToken, controller.signal)
      .then((list) => {
        if (!controller.signal.aborted) setPendingInvites(list);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [accessToken, shopId, activeShop?.role, activeTab, loadDashboard]);

  if (!accessToken || !activeShop) {
    return null;
  }

  const isOwner = activeShop.role === 'OWNER';
  const navItems: Array<{ id: R3Tab; label: string; Icon: typeof LayoutDashboard }> = [
    { id: 'dashboard', label: 'Dashboard', Icon: LayoutDashboard },
    { id: 'voice', label: 'Voice', Icon: Mic },
    { id: 'customers', label: 'Customers', Icon: Users },
    ...(isOwner
      ? [
          { id: 'reminders' as const, label: 'Reminders', Icon: BellRing },
          { id: 'team' as const, label: 'Team', Icon: UsersRound },
        ]
      : []),
    { id: 'settings', label: 'Settings', Icon: Settings },
  ];

  return (
    <div className="min-h-screen bg-stone-50 text-stone-900">
      <header className="sticky top-0 z-30 border-b border-stone-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-800 font-black text-white">
              VK
            </div>
            <div>
              <div className="text-base font-extrabold text-stone-900">VoiceKhata</div>
              <div className="text-[11px] font-medium text-stone-500">{activeShop.name}</div>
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
                {activeShop.role}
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
                        className={`flex w-full items-center justify-between rounded-lg px-3 py-1.5 text-left text-xs font-semibold ${
                          s.id === activeShop.id
                            ? 'bg-emerald-50 text-emerald-800'
                            : 'text-stone-700 hover:bg-stone-50'
                        }`}
                      >
                        <span>{s.name}</span>
                        <span className="text-[10px] font-bold text-stone-500">{s.role}</span>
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
                  className="mt-1 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs font-bold text-rose-700 hover:bg-rose-50"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  Sign Out
                </button>
              </div>
            )}
          </div>
        </div>

        <nav className="mx-auto flex max-w-5xl gap-1 overflow-x-auto px-4 pb-2">
          {navItems.map(({ id, label, Icon }) => (
            <button
              key={id}
              type="button"
              onClick={() => setActiveTab(id)}
              className={`inline-flex min-h-[36px] shrink-0 items-center gap-1.5 rounded-xl px-3 text-xs font-bold transition ${
                activeTab === id
                  ? 'bg-emerald-800 text-white'
                  : 'text-stone-600 hover:bg-stone-100'
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {label}
            </button>
          ))}
        </nav>
      </header>

      <main className="mx-auto max-w-5xl px-4 py-6">
        {pendingInvites.length > 0 && (
          <div className="mb-5 space-y-2 rounded-2xl border border-emerald-200 bg-emerald-50 p-4">
            <div className="text-xs font-extrabold uppercase tracking-wider text-emerald-900">
              Pending Shop Invitations ({pendingInvites.length})
            </div>
            {pendingInvites.map((inv) => (
              <div
                key={inv.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200 bg-white px-3.5 py-2.5 text-xs"
              >
                <div>
                  <span className="font-bold text-stone-900">{inv.shop_name}</span>{' '}
                  <span className="text-stone-600">
                    ({inv.shop_location || 'India'}) • Role: {inv.intended_role}
                  </span>
                </div>
                <button
                  type="button"
                  disabled={acceptingInviteId !== null}
                  onClick={async () => {
                    setAcceptingInviteId(inv.id);
                    setError(null);
                    try {
                      const res = await r3Api.acceptInvitation(accessToken, inv.id);
                      setPendingInvites((prev) => prev.filter((item) => item.id !== inv.id));
                      await selectShop(res.shop_id);
                    } catch (err) {
                      setError(
                        err instanceof R3ApiError ? err.detail : 'Unable to accept invitation.',
                      );
                    } finally {
                      setAcceptingInviteId(null);
                    }
                  }}
                  className="rounded-lg bg-emerald-800 px-3 py-1.5 font-bold text-white hover:bg-emerald-900 disabled:opacity-60"
                >
                  {acceptingInviteId === inv.id ? 'Joining...' : 'Accept & Switch'}
                </button>
              </div>
            ))}
          </div>
        )}
        {activeTab === 'dashboard' && (
          <R3DashboardTab
            summary={summary}
            loading={loading}
            error={error}
            onRefresh={() => void loadDashboard()}
            onNavigate={setActiveTab}
            onSelectCustomer={(cid) => {
              setSelectedCustomerId(cid);
              setActiveTab('customers');
            }}
          />
        )}

        {activeTab === 'voice' && (
          <R3VoiceTab
            accessToken={accessToken}
            shopId={activeShop.id}
            shopContextVersion={shopContextVersion}
            shopName={activeShop.name}
            defaultLanguage={activeShop.default_language}
            onDataChanged={() => void loadDashboard()}
          />
        )}

        {activeTab === 'customers' && (
          <R3CustomersTab
            accessToken={accessToken}
            shopId={activeShop.id}
            shopContextVersion={shopContextVersion}
            userRole={activeShop.role}
            initialCustomerId={selectedCustomerId}
            onDataChanged={() => void loadDashboard()}
          />
        )}

        {activeTab === 'reminders' && isOwner && (
          <R3RemindersTab
            accessToken={accessToken}
            shopId={activeShop.id}
            shopContextVersion={shopContextVersion}
          />
        )}

        {activeTab === 'team' && isOwner && (
          <R3TeamTab
            accessToken={accessToken}
            shopId={activeShop.id}
            shopContextVersion={shopContextVersion}
          />
        )}

        {activeTab === 'settings' && (
          <R3SettingsTab
            accessToken={accessToken}
            shopId={activeShop.id}
            shopContextVersion={shopContextVersion}
            onShopUpdated={() => {
              void loadDashboard();
              void selectShop(activeShop.id);
            }}
          />
        )}
      </main>
    </div>
  );
}
