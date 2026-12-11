import { useEffect, useState } from 'react';
import { Building2, CheckCircle2, ChevronRight, LogOut, ShieldAlert, UserPlus } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { useTranslation } from '../../hooks/useTranslation';
import { AuthApiError } from '../../services/authApi';
import { R3ApiError, r3Api } from '../../services/r3Api';
import type { R3UserInvitation } from '../../types/r3';
import { BrandLogo } from '../ui/BrandLogo';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { InlineBanner } from '../ui/FeedbackStates';
import { LanguageSelector } from '../ui/LanguageSelector';
import { RoleBadge } from '../ui/StatusBadge';
import { AcceptInviteByCodeForm } from './AcceptInviteByCodeForm';

export function ShopSelectView() {
  const { accessToken, user, shops, selectShop, logout } = useAuth();
  const { t, mapError } = useTranslation();
  const [selectingId, setSelectingId] = useState<number | null>(null);
  const [acceptingId, setAcceptingId] = useState<number | null>(null);
  const [invitations, setInvitations] = useState<R3UserInvitation[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    const controller = new AbortController();
    r3Api
      .getMyInvitations(accessToken, controller.signal)
      .then((list) => {
        if (!controller.signal.aborted) setInvitations(list);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [accessToken]);

  const handleSelect = async (shopId: number) => {
    setSelectingId(shopId);
    setError(null);
    try {
      await selectShop(shopId);
    } catch (err) {
      setError(
        err instanceof AuthApiError ? mapError(err.status, err.detail) : mapError(undefined),
      );
    } finally {
      setSelectingId(null);
    }
  };

  const handleAcceptInvitation = async (invitationId: number) => {
    if (!accessToken) return;
    setAcceptingId(invitationId);
    setError(null);
    try {
      const res = await r3Api.acceptInvitation(accessToken, invitationId);
      setInvitations((prev) => prev.filter((i) => i.id !== invitationId));
      await selectShop(res.shop_id);
    } catch (err) {
      setError(
        err instanceof R3ApiError || err instanceof AuthApiError
          ? mapError(err.status, err.detail)
          : mapError(undefined),
      );
    } finally {
      setAcceptingId(null);
    }
  };

  return (
    <div className="min-h-screen bg-[#F8FAF9] px-4 py-8 text-[#0F172A] sm:py-12">
      <div className="mx-auto max-w-lg space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <BrandLogo />
          <div className="flex items-center gap-2">
            <LanguageSelector compact id="shop-select-language" />
            <Button type="button" variant="outline" size="sm" onClick={() => void logout()}>
              <LogOut className="h-4 w-4" />
              {t('auth.signOut')}
            </Button>
          </div>
        </div>

        <Card className="p-6 sm:p-8">
          <p className="text-xs font-bold uppercase tracking-wider text-[#059669]">
            {user?.masked_phone}
          </p>
          <h1 className="mt-1 text-2xl font-semibold text-[#0F172A]">{t('auth.shopSelectTitle')}</h1>
          <p className="mt-1 text-xs text-[#475569]">
            {t('auth.shopSelectSubtitle')}
          </p>

          {error && (
            <div className="mt-4">
              <InlineBanner tone="error" message={error} />
            </div>
          )}

          {invitations.length > 0 && (
            <div className="mt-5 space-y-3 rounded-2xl border border-emerald-200 bg-[#D1FAE5]/40 p-4">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[#064E3B]">
                <UserPlus className="h-4 w-4" />
                {t('auth.pendingInvitesTitle', { count: invitations.length })}
              </div>
              {invitations.map((inv) => (
                <div
                  key={inv.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200 bg-white p-3.5"
                >
                  <div>
                    <div className="text-sm font-semibold text-[#0F172A]">{inv.shop_name}</div>
                    <div className="mt-0.5 flex items-center gap-2 text-xs text-[#475569]">
                      <span>{inv.shop_location || 'India'}</span>
                      <RoleBadge role={inv.intended_role} />
                    </div>
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    loading={acceptingId === inv.id}
                    disabled={acceptingId !== null}
                    onClick={() => void handleAcceptInvitation(inv.id)}
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    {acceptingId === inv.id ? t('auth.acceptingInvite') : t('auth.acceptInvite')}
                  </Button>
                </div>
              ))}
            </div>
          )}

          <div className="mt-5">
            <AcceptInviteByCodeForm />
          </div>

          <div className="mt-5">
            {shops.length === 0 ? (
              <div className="rounded-2xl border border-amber-200 bg-amber-50 p-5 text-center">
                <ShieldAlert className="mx-auto h-8 w-8 text-amber-600" />
                <h2 className="mt-2 text-base font-semibold text-amber-950">
                  {t('auth.noShopsTitle')}
                </h2>
                <p className="mt-1 text-xs text-amber-900">
                  {t('auth.noShopsDesc')}
                </p>
              </div>
            ) : (
              <div className="space-y-2.5">
                {shops.map((shop) => (
                  <button
                    key={shop.id}
                    type="button"
                    disabled={selectingId !== null}
                    onClick={() => void handleSelect(shop.id)}
                    className="flex w-full items-center justify-between rounded-2xl border border-slate-200 bg-[#F8FAF9] p-4 text-left transition hover:border-[#059669] hover:bg-[#D1FAE5]/35 disabled:opacity-60"
                  >
                    <div className="flex items-center gap-3">
                      <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-[#064E3B] text-white">
                        <Building2 className="h-5 w-5" />
                      </div>
                      <div>
                        <div className="text-sm font-semibold text-[#0F172A]">{shop.name}</div>
                        <div className="mt-0.5 flex items-center gap-2 text-xs text-[#64748B]">
                          <span>{shop.location || 'India'}</span>
                          <RoleBadge role={shop.role} />
                        </div>
                      </div>
                    </div>
                    <ChevronRight className="h-5 w-5 text-[#64748B]" />
                  </button>
                ))}
              </div>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}
