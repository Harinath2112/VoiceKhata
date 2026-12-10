import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, UserPlus } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { useTranslation } from '../../hooks/useTranslation';
import { isMatchingShopContext, R3ApiError, r3Api } from '../../services/r3Api';
import type { R3DashboardSummary, R3Tab, R3UserInvitation } from '../../types/r3';
import { AppShell } from '../layout/AppShell';
import { R3CustomersTab } from '../r3/R3CustomersTab';
import { R3DashboardTab } from '../r3/R3DashboardTab';
import { R3RemindersTab } from '../r3/R3RemindersTab';
import { R3ReportsTab } from '../r3/R3ReportsTab';
import { R3SettingsTab } from '../r3/R3SettingsTab';
import { R3TeamTab } from '../r3/R3TeamTab';
import { R3VoiceTab } from '../r3/R3VoiceTab';
import { Button } from '../ui/Button';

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
  const { t, mapError } = useTranslation();
  const [activeTab, setActiveTab] = useState<R3Tab>('dashboard');
  const [selectedCustomerId, setSelectedCustomerId] = useState<number | null>(null);
  const [voiceCustomerContext, setVoiceCustomerContext] = useState<{
    id: number;
    name: string;
  } | null>(null);
  const [summary, setSummary] = useState<R3DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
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
        setError(
          err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined),
        );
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

  return (
    <AppShell
      activeTab={activeTab}
      onSelectTab={setActiveTab}
      user={user}
      shops={shops}
      activeShop={activeShop}
      onSelectShop={(id) => void selectShop(id)}
      onLogout={() => void logout()}
    >
      {pendingInvites.length > 0 && (
        <div className="mb-5 space-y-2 rounded-2xl border border-emerald-200 bg-[#D1FAE5]/45 p-4">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[#064E3B]">
            <UserPlus className="h-4 w-4" />
            {t('auth.pendingInvitesTitle', { count: pendingInvites.length })}
          </div>
          {pendingInvites.map((inv) => (
            <div
              key={inv.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200 bg-white px-3.5 py-2.5 text-xs"
            >
              <div>
                <span className="font-bold text-[#0F172A]">{inv.shop_name}</span>{' '}
                <span className="text-[#475569]">
                  ({inv.shop_location || 'India'}) • {inv.intended_role === 'OWNER' ? t('common.owner') : t('common.employee')}
                </span>
              </div>
              <Button
                type="button"
                size="sm"
                loading={acceptingInviteId === inv.id}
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
                      err instanceof R3ApiError
                        ? mapError(err.status, err.detail)
                        : mapError(undefined),
                    );
                  } finally {
                    setAcceptingInviteId(null);
                  }
                }}
              >
                <CheckCircle2 className="h-3.5 w-3.5" />
                {acceptingInviteId === inv.id ? t('auth.acceptingInvite') : t('auth.acceptInvite')}
              </Button>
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
          selectedCustomerContext={voiceCustomerContext}
          onClearCustomerContext={() => setVoiceCustomerContext(null)}
          onOpenCustomerProfile={(cid) => {
            setSelectedCustomerId(cid);
            setActiveTab('customers');
          }}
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
          onOpenVoiceForCustomer={(cust) => {
            setVoiceCustomerContext(cust);
            setActiveTab('voice');
          }}
          onDataChanged={() => void loadDashboard()}
        />
      )}

      {activeTab === 'reports' && isOwner && (
        <R3ReportsTab
          accessToken={accessToken}
          shopId={activeShop.id}
          shopContextVersion={shopContextVersion}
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
    </AppShell>
  );
}
