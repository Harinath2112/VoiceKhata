import { useEffect, useState } from 'react';
import { Building2, CheckCircle2, ChevronRight, LogOut, ShieldAlert, UserPlus } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { AuthApiError } from '../../services/authApi';
import { R3ApiError, r3Api } from '../../services/r3Api';
import type { R3UserInvitation } from '../../types/r3';

export function ShopSelectView() {
  const { accessToken, user, shops, selectShop, logout } = useAuth();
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
      setError(err instanceof AuthApiError ? err.detail : 'Unable to select shop.');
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
          ? err.detail
          : 'Unable to accept invitation.',
      );
    } finally {
      setAcceptingId(null);
    }
  };

  return (
    <div className="min-h-screen bg-stone-50 px-4 py-10 text-stone-900">
      <div className="mx-auto max-w-lg space-y-6 rounded-3xl border border-stone-200 bg-white p-6 shadow-xl sm:p-8">
        <div className="flex items-center justify-between">
          <div>
            <p className="text-xs font-bold uppercase tracking-wider text-emerald-700">
              Signed in as {user?.masked_phone}
            </p>
            <h1 className="mt-1 text-2xl font-extrabold text-stone-900">Select a shop</h1>
          </div>
          <button
            type="button"
            onClick={() => void logout()}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl border border-stone-300 px-3 text-xs font-bold text-stone-700 hover:bg-stone-100"
          >
            <LogOut className="h-4 w-4" />
            <span>Sign out</span>
          </button>
        </div>

        {error && (
          <div
            role="alert"
            className="rounded-xl border border-red-200 bg-red-50 p-3 text-xs font-semibold text-red-800"
          >
            {error}
          </div>
        )}

        {invitations.length > 0 && (
          <div className="space-y-3 rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4">
            <div className="flex items-center gap-2 text-xs font-extrabold uppercase tracking-wider text-emerald-900">
              <UserPlus className="h-4 w-4" />
              Pending Shop Invitations
            </div>
            {invitations.map((inv) => (
              <div
                key={inv.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200 bg-white p-3.5"
              >
                <div>
                  <div className="text-sm font-extrabold text-stone-900">{inv.shop_name}</div>
                  <div className="text-xs text-stone-600">
                    {inv.shop_location || 'India'} • Role:{' '}
                    <span className="font-bold">{inv.intended_role}</span>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={acceptingId !== null}
                  onClick={() => void handleAcceptInvitation(inv.id)}
                  className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl bg-emerald-800 px-3.5 text-xs font-bold text-white hover:bg-emerald-900 disabled:opacity-60"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  {acceptingId === inv.id ? 'Joining...' : 'Accept & Join'}
                </button>
              </div>
            ))}
          </div>
        )}

        {shops.length === 0 ? (
          <div className="rounded-2xl border border-amber-300 bg-amber-50 p-5 text-center">
            <ShieldAlert className="mx-auto h-8 w-8 text-amber-700" />
            <h2 className="mt-2 text-base font-bold text-amber-950">No Active Shop Memberships</h2>
            <p className="mt-1 text-xs text-amber-900">
              Your account currently has no active shop access. Accept a pending invitation above,
              contact a shop owner, or sign out and register a new shop.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {shops.map((shop) => (
              <button
                key={shop.id}
                type="button"
                disabled={selectingId !== null}
                onClick={() => void handleSelect(shop.id)}
                className="flex w-full items-center justify-between rounded-2xl border border-stone-200 bg-stone-50 p-4 text-left transition hover:border-emerald-600 hover:bg-emerald-50/50 disabled:opacity-60"
              >
                <div className="flex items-center gap-3">
                  <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-emerald-800 text-white">
                    <Building2 className="h-5 w-5" />
                  </div>
                  <div>
                    <div className="text-sm font-extrabold text-stone-900">{shop.name}</div>
                    <div className="text-xs text-stone-600">
                      {shop.location || 'India'} • Role:{' '}
                      <span className="font-bold">{shop.role}</span>
                    </div>
                  </div>
                </div>
                <ChevronRight className="h-5 w-5 text-stone-400" />
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
