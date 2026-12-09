import { useEffect, useState } from 'react';
import { LogOut, Save, Store, UserCheck } from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { R3ApiError, r3Api } from '../../services/r3Api';
import type { R3ShopSettings, R3SupportedLang } from '../../types/r3';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { InlineBanner, PageHeader } from '../ui/FeedbackStates';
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
        setError(err instanceof R3ApiError ? err.detail : 'Failed to load shop settings.');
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
      setMessage('Shop settings saved.');
      onShopUpdated();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to update settings.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="mx-auto max-w-2xl space-y-5">
      <PageHeader
        title="Settings & Account"
        subtitle="Manage your active shop profile and view account details."
        actions={settings?.role ? <RoleBadge role={settings.role} /> : undefined}
      />

      {!isOwner && settings && (
        <InlineBanner
          tone="warning"
          title="Read-Only Shop Settings"
          message={`You have ${settings.role} access. Only shop owners can modify shop profile settings.`}
        />
      )}

      {error && <InlineBanner tone="error" message={error} />}
      {message && <InlineBanner tone="success" message={message} />}

      <Card className="p-6">
        <div className="mb-4 flex items-center gap-2">
          <Store className="h-4 w-4 text-[#059669]" />
          <h2 className="text-sm font-semibold text-[#0F172A]">Shop Profile</h2>
        </div>

        <form onSubmit={handleSave} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">Shop Name</label>
            <input
              type="text"
              value={name}
              disabled={!isOwner || saving}
              onChange={(e) => setName(e.target.value)}
              required
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm disabled:bg-slate-100"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">Location</label>
            <input
              type="text"
              value={location}
              disabled={!isOwner || saving}
              onChange={(e) => setLocation(e.target.value)}
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm disabled:bg-slate-100"
            />
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-bold text-[#0F172A]">
                Default Language
              </label>
              <select
                value={defaultLanguage}
                disabled={!isOwner || saving}
                onChange={(e) => setDefaultLanguage(e.target.value as R3SupportedLang)}
                className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm disabled:bg-slate-100"
              >
                <option value="en-IN">English (India)</option>
                <option value="hi-IN">Hindi (हिन्दी)</option>
                <option value="te-IN">Telugu (తెలుగు)</option>
                <option value="kn-IN">Kannada (ಕನ್ನಡ)</option>
                <option value="ta-IN">Tamil (தமிழ்)</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-bold text-[#0F172A]">Timezone</label>
              <input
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
              {saving ? 'Saving...' : 'Save Settings'}
            </Button>
          )}
        </form>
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
            <div className="text-xs text-[#64748B]">
              {user?.masked_phone} • Active Role: {settings?.role ?? 'MEMBER'}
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
          Sign Out
        </Button>
      </Card>
    </div>
  );
}
