import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { CheckCircle2, UserPlus } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { useTranslation } from '../../hooks/useTranslation';
import { isMatchingShopContext, R3ApiError, r3Api } from '../../services/r3Api';
import type { R3DashboardSummary, R3Tab, R3UserInvitation } from '../../types/r3';
import {
  createLazyTabLoader,
  isSummaryBoundToContext,
  sanitizeActiveTabForRole,
} from '../../utils/tabModules';
import { AppShell } from '../layout/AppShell';
import { R3DashboardTab } from '../r3/R3DashboardTab';
import { R3VoiceTab } from '../r3/R3VoiceTab';
import { Button } from '../ui/Button';
import { TabLoadingSkeleton } from '../ui/FeedbackStates';
import { LazyModuleBoundary } from '../ui/LazyModuleBoundary';

const loadCustomersTab = () =>
  import('../r3/R3CustomersTab').then((m) => ({ default: m.R3CustomersTab }));
const loadReportsTab = () =>
  import('../r3/R3ReportsTab').then((m) => ({ default: m.R3ReportsTab }));
const loadRemindersTab = () =>
  import('../r3/R3RemindersTab').then((m) => ({ default: m.R3RemindersTab }));
const loadTeamTab = () =>
  import('../r3/R3TeamTab').then((m) => ({ default: m.R3TeamTab }));
const loadSettingsTab = () =>
  import('../r3/R3SettingsTab').then((m) => ({ default: m.R3SettingsTab }));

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
  const [summaryState, setSummaryState] = useState<{
    shopId: number;
    shopContextVersion: number;
    data: R3DashboardSummary;
  } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingInvites, setPendingInvites] = useState<R3UserInvitation[]>([]);
  const [acceptingInviteId, setAcceptingInviteId] = useState<number | null>(null);
  const [lazyRetryNonce, setLazyRetryNonce] = useState(0);

  // Recreate lazy wrappers on explicit user retry so React does not replay a cached rejected Promise.
  const LazyCustomersTab = useMemo(() => lazy(createLazyTabLoader(loadCustomersTab)), [lazyRetryNonce]);
  const LazyReportsTab = useMemo(() => lazy(createLazyTabLoader(loadReportsTab)), [lazyRetryNonce]);
  const LazyRemindersTab = useMemo(() => lazy(createLazyTabLoader(loadRemindersTab)), [lazyRetryNonce]);
  const LazyTeamTab = useMemo(() => lazy(createLazyTabLoader(loadTeamTab)), [lazyRetryNonce]);
  const LazySettingsTab = useMemo(() => lazy(createLazyTabLoader(loadSettingsTab)), [lazyRetryNonce]);

  const shopId = activeShop?.id ?? null;
  const activeShopRef = useRef(shopId);
  const activeCtxVerRef = useRef(shopContextVersion);
  activeShopRef.current = shopId;
  activeCtxVerRef.current = shopContextVersion;

  const loadDashboard = useCallback(
    async (signal?: AbortSignal) => {
      if (!accessToken || shopId == null) return;
      const reqShopId = shopId;
      const reqCtxVer = shopContextVersion;
      setLoading(true);
      setError(null);
      try {
        const res = await r3Api.getDashboard(accessToken, signal);
        if (
          signal?.aborted ||
          activeShopRef.current !== reqShopId ||
          activeCtxVerRef.current !== reqCtxVer ||
          !isMatchingShopContext(reqShopId, res.shop_id)
        ) {
          return;
        }
        setSummaryState({ shopId: reqShopId, shopContextVersion: reqCtxVer, data: res });
      } catch (err) {
        if (
          signal?.aborted ||
          activeShopRef.current !== reqShopId ||
          activeCtxVerRef.current !== reqCtxVer
        ) {
          return;
        }
        setError(
          err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined),
        );
      } finally {
        if (
          !signal?.aborted &&
          activeShopRef.current === reqShopId &&
          activeCtxVerRef.current === reqCtxVer
        ) {
          setLoading(false);
        }
      }
    },
    [accessToken, shopId, shopContextVersion],
  );

  // Clear previous shop state immediately on shop/context switch and abort stale requests
  useEffect(() => {
    setSummaryState(null);
    setSelectedCustomerId(null);
    setError(null);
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
  }, [accessToken, shopId, shopContextVersion, loadDashboard]);

  // Keep stored tab aligned with current shop membership role without wiping dashboard state
  useEffect(() => {
    if (activeShop) {
      const safeTab = sanitizeActiveTabForRole(activeShop.role, activeTab);
      if (safeTab !== activeTab) {
        setActiveTab(safeTab);
      }
    }
  }, [activeShop?.role, activeTab]);

  if (!accessToken || !activeShop) {
    return null;
  }

  const isOwner = activeShop.role === 'OWNER';
  const effectiveTab = sanitizeActiveTabForRole(activeShop.role, activeTab);
  const activeSummary = isSummaryBoundToContext(summaryState, activeShop.id, shopContextVersion)
    ? summaryState!.data
    : null;

  return (
    <AppShell
      activeTab={effectiveTab}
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

      {effectiveTab === 'dashboard' && (
        <R3DashboardTab
          summary={activeSummary}
          userRole={activeShop.role}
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

      {effectiveTab === 'voice' && (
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

      {(effectiveTab === 'customers' ||
        effectiveTab === 'reports' ||
        effectiveTab === 'reminders' ||
        effectiveTab === 'team' ||
        effectiveTab === 'settings') && (
        <LazyModuleBoundary
          fallbackMessage={t('errors.generic')}
          retryLabel={t('common.retry')}
          homeLabel={t('nav.home')}
          resetKey={`${activeShop.id}:${shopContextVersion}:${effectiveTab}`}
          onRetry={() => setLazyRetryNonce((n) => n + 1)}
          onNavigateHome={() => setActiveTab('dashboard')}
        >
          <Suspense fallback={<TabLoadingSkeleton />}>
            {effectiveTab === 'customers' && (
              <LazyCustomersTab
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

            {effectiveTab === 'reports' && isOwner && (
              <LazyReportsTab
                accessToken={accessToken}
                shopId={activeShop.id}
                shopContextVersion={shopContextVersion}
              />
            )}

            {effectiveTab === 'reminders' && isOwner && (
              <LazyRemindersTab
                accessToken={accessToken}
                shopId={activeShop.id}
                shopContextVersion={shopContextVersion}
              />
            )}

            {effectiveTab === 'team' && isOwner && (
              <LazyTeamTab
                accessToken={accessToken}
                shopId={activeShop.id}
                shopContextVersion={shopContextVersion}
              />
            )}

            {effectiveTab === 'settings' && (
              <LazySettingsTab
                accessToken={accessToken}
                shopId={activeShop.id}
                shopContextVersion={shopContextVersion}
                onShopUpdated={() => {
                  void loadDashboard();
                  void selectShop(activeShop.id);
                }}
              />
            )}
          </Suspense>
        </LazyModuleBoundary>
      )}
    </AppShell>
  );
}
