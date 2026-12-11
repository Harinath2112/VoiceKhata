import { useState } from 'react';
import { UserPlus } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { useTranslation } from '../../hooks/useTranslation';
import { R3ApiError, r3Api } from '../../services/r3Api';
import { AuthApiError } from '../../services/authApi';
import { Button } from '../ui/Button';
import { InlineBanner } from '../ui/FeedbackStates';
import { PasswordInput } from './PasswordInput';

export function AcceptInviteByCodeForm() {
  const { accessToken, refreshShops, selectShop } = useAuth();
  const { t, mapError } = useTranslation();
  const [invId, setInvId] = useState('');
  const [invSecret, setInvSecret] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!accessToken) return null;

  const handleAccept = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setError(null);
    const parsedId = Number.parseInt(invId.trim(), 10);
    if (!Number.isFinite(parsedId) || parsedId < 1) {
      setError(t('errors.validation'));
      return;
    }
    if (invSecret.trim().length < 8) {
      setError(t('errors.invalidInvitationSecret'));
      return;
    }
    setBusy(true);
    try {
      const res = await r3Api.acceptInvitation(accessToken, parsedId, invSecret.trim());
      setInvId('');
      setInvSecret('');
      await refreshShops();
      await selectShop(res.shop_id);
    } catch (err) {
      setError(
        err instanceof R3ApiError || err instanceof AuthApiError
          ? mapError(err.status, err.detail)
          : mapError(undefined),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={handleAccept} className="space-y-3 rounded-2xl border border-slate-200 bg-[#F8FAF9] p-4" noValidate>
      <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-[#064E3B]">
        <UserPlus className="h-4 w-4" />
        <span>{t('auth.acceptInviteByCodeTitle')}</span>
      </div>
      <p className="text-xs text-[#475569]">{t('auth.acceptInviteByCodeHint')}</p>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor="accept-inv-id" className="mb-1 block text-xs font-bold uppercase tracking-wider text-[#0F172A]">
            {t('auth.invitationIdLabel')}
          </label>
          <input
            id="accept-inv-id"
            type="text"
            inputMode="numeric"
            autoComplete="off"
            placeholder={t('auth.invitationIdPlaceholder')}
            value={invId}
            onChange={(e) => setInvId(e.target.value.replace(/[^\d]/g, ''))}
            className="min-h-[46px] w-full rounded-xl border border-slate-300 bg-white px-3.5 text-sm text-[#0F172A] outline-none focus:border-[#059669] focus:ring-2 focus:ring-[#D1FAE5]"
          />
        </div>
        <PasswordInput
          id="accept-inv-secret"
          label={t('auth.invitationSecretLabel')}
          value={invSecret}
          onChange={setInvSecret}
          placeholder={t('auth.invitationSecretPlaceholder')}
          autoComplete="off"
        />
      </div>
      {error && <InlineBanner tone="error" message={error} />}
      <Button type="submit" size="md" loading={busy}>
        {busy ? t('auth.acceptingInvite') : t('auth.acceptInvite')}
      </Button>
    </form>
  );
}
