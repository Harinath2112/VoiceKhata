import { useEffect, useState } from 'react';
import { LogOut, Save, Store, UserCheck } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { useTranslation } from '../../hooks/useTranslation';
import { R3ApiError, r3Api } from '../../services/r3Api';
import type { R3ShopSettings, R3SupportedLang } from '../../types/r3';
import { AccountSecurityPanel } from '../auth/AccountSecurityPanel';
import { AcceptInviteByCodeForm } from '../auth/AcceptInviteByCodeForm';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { InlineBanner, PageHeader } from '../ui/FeedbackStates';
import { LanguageSelector } from '../ui/LanguageSelector';
import { RoleBadge } from '../ui/StatusBadge';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
  onShopUpdated: () => void;
}

export function R3SettingsTab({
  accessToken,
  shopId,
  shopContextVersion,
  onShopUpdated,
}: Props) {
  const { user, logout } = useAuth();
  const { t, mapError } = useTranslation();
  const [settings, setSettings] = useState<R3ShopSettings | null>(null);
  const [name, setName] = useState('');
  const [location, setLocation] = useState('');
  const [defaultLanguage, setDefaultLanguage] = useState<R3SupportedLang>('en-IN');
  const [timezone, setTimezone] = useState('Asia/Kolkata');
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    setMessage(null);
    r3Api
      .getSettings(accessToken, controller.signal)
      .then((res) => {
        if (res.shop_id !== shopId) return;
        setSettings(res);
        setName(res.name);
        setLocation(res.location);
        setDefaultLanguage((res.default_language as R3SupportedLang) || 'en-IN');
        setTimezone(res.timezone || 'Asia/Kolkata');
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setError(
          err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined),
        );
      });
    return () => controller.abort();
  }, [accessToken, shopId]);

  const isOwner = settings?.role === 'OWNER';

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isOwner) return;
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const updated = await r3Api.updateSettings(
        accessToken,
        {
          name,
          location,
          default_language: defaultLanguage,
          timezone,
        },
        { shopId, shopContextVersion },
      );
      setSettings(updated);
      setMessage(t('settings.savedSuccess'));
      onShopUpdated();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="mx-auto max-w-2xl space-y-5">
      <PageHeader
        title={t('settings.title')}
        subtitle={t('settings.subtitle', { shopName: settings?.name ?? '' })}
        actions={settings?.role ? <RoleBadge role={settings.role} /> : undefined}
      />

      {!isOwner && settings && (
        <InlineBanner
          tone="warning"
          title={t('settings.readOnlyTitle')}
          message={t('settings.readOnlyDesc', {
            role: settings.role === 'OWNER' ? t('common.owner') : t('common.employee'),
          })}
        />
      )}

      {error && <InlineBanner tone="error" message={error} />}
      {message && <InlineBanner tone="success" message={message} />}

      {/* Personal Interface Language (Available to both Owner & Employee) */}
      <Card className="p-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="text-sm font-semibold text-[#0F172A]">
              {t('settings.personalPrefsTitle')}
            </h2>
            <p className="mt-0.5 text-xs text-[#475569]">{t('settings.personalLangHint')}</p>
          </div>
          <LanguageSelector id="settings-personal-language" />
        </div>
      </Card>

      <Card className="p-6">
        <div className="mb-4 flex items-center gap-2">
          <Store className="h-4 w-4 text-[#059669]" />
          <h2 className="text-sm font-semibold text-[#0F172A]">{t('settings.shopProfile')}</h2>
        </div>

        <form onSubmit={handleSave} className="space-y-4">
          <div>
            <label htmlFor="settings-shop-name" className="mb-1 block text-xs font-bold text-[#0F172A]">
              {t('settings.shopNameLabel')}
            </label>
            <input
              id="settings-shop-name"
              type="text"
              value={name}
              disabled={!isOwner || saving}
              onChange={(e) => setName(e.target.value)}
              required
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm disabled:bg-slate-100"
            />
          </div>
          <div>
            <label htmlFor="settings-location" className="mb-1 block text-xs font-bold text-[#0F172A]">
              {t('settings.locationLabel')}
            </label>
            <input
              id="settings-location"
              type="text"
              value={location}
              disabled={!isOwner || saving}
              onChange={(e) => setLocation(e.target.value)}
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm disabled:bg-slate-100"
            />
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="settings-shop-lang" className="mb-1 block text-xs font-bold text-[#0F172A]">
                {t('settings.shopLangLabel')}
              </label>
              <select
                id="settings-shop-lang"
                value={defaultLanguage}
                disabled={!isOwner || saving}
                onChange={(e) => setDefaultLanguage(e.target.value as R3SupportedLang)}
                className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm disabled:bg-slate-100"
              >
                <option value="en-IN">English (India)</option>
                <option value="hi-IN">हिन्दी (Hindi)</option>
                <option value="te-IN">తెలుగు (Telugu)</option>
                <option value="kn-IN">ಕನ್ನಡ (Kannada)</option>
                <option value="ta-IN">தமிழ் (Tamil)</option>
              </select>
            </div>
            <div>
              <label htmlFor="settings-timezone" className="mb-1 block text-xs font-bold text-[#0F172A]">
                {t('settings.timezoneLabel')}
              </label>
              <input
                id="settings-timezone"
                type="text"
                value={timezone}
                disabled={!isOwner || saving}
                onChange={(e) => setTimezone(e.target.value)}
                className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm disabled:bg-slate-100"
              />
            </div>
          </div>
          {isOwner && (
            <Button type="submit" loading={saving}>
              <Save className="h-4 w-4" />
              {saving ? t('settings.saving') : t('settings.saveSettings')}
            </Button>
          )}
        </form>
      </Card>

      <AccountSecurityPanel />

      <Card className="p-6">
        <AcceptInviteByCodeForm />
      </Card>

      <Card className="flex flex-wrap items-center justify-between gap-4 p-6">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#D1FAE5] text-[#064E3B]">
            <UserCheck className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-semibold text-[#0F172A]">
              {user?.display_name ?? 'Account'}
            </div>
            <div className="text-xs text-[#475569]">
              {user?.masked_phone} •{' '}
              {t('settings.activeRole', {
                role:
                  settings?.role === 'OWNER'
                    ? t('common.owner')
                    : settings?.role === 'EMPLOYEE'
                      ? t('common.employee')
                      : settings?.role ?? '',
              })}
            </div>
          </div>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void logout()}
          className="border-rose-200 text-rose-700 hover:bg-rose-50"
        >
          <LogOut className="h-4 w-4" />
          {t('nav.signOut')}
        </Button>
      </Card>

      <Card className="p-6 space-y-2">
        <div className="text-sm font-semibold text-[#0F172A]">{t('reminders.manualSmsTitle')}</div>
        <p className="text-xs text-[#475569]">{t('reminders.manualSmsExplain')}</p>
        <p className="text-[11px] text-[#475569]">{t('reminders.carrierChargesNote')}</p>
      </Card>
    </div>
  );
}
