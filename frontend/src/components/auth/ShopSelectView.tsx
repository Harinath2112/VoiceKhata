import { useState } from 'react';
import { Building2, ChevronRight, LogOut, ShieldAlert } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { AuthApiError } from '../../services/authApi';

export function ShopSelectView() {
  const { user, shops, selectShop, logout } = useAuth();
  const [selectingId, setSelectingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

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

  return (
    <div className="min-h-screen bg-stone-50 px-4 py-10 text-stone-900">
      <div className="mx-auto max-w-lg rounded-3xl border border-stone-200 bg-white p-6 shadow-xl sm:p-8">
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
          <div role="alert" className="mt-4 rounded-xl border border-red-200 bg-red-50 p-3 text-xs font-semibold text-red-800">
            {error}
          </div>
        )}

        {shops.length === 0 ? (
          <div className="mt-6 rounded-2xl border border-amber-300 bg-amber-50 p-5 text-center">
            <ShieldAlert className="mx-auto h-8 w-8 text-amber-700" />
            <h2 className="mt-2 text-base font-bold text-amber-950">No Active Shop Memberships</h2>
            <p className="mt-1 text-xs text-amber-900">
              Your account currently has no active shop access. Contact a shop owner to be invited,
              or sign out and register a new shop.
            </p>
          </div>
        ) : (
          <div className="mt-6 space-y-3">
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
                      {shop.location || 'India'} • Role: <span className="font-bold">{shop.role}</span>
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
