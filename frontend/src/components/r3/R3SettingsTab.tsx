import { useEffect, useState } from 'react';
import { Save, Shield } from 'lucide-react';
import { R3ApiError, r3Api } from '../../services/r3Api';
import type { R3ShopSettings, R3SupportedLang } from '../../types/r3';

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
    <div className="mx-auto max-w-xl rounded-2xl border border-stone-200 bg-white p-6 shadow-sm">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-extrabold text-stone-900">Shop Settings</h1>
          <p className="text-xs text-stone-500">Manage preferences for the active shop.</p>
        </div>
        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-3 py-1 text-xs font-bold text-emerald-800">
          <Shield className="h-3.5 w-3.5" />
          {settings?.role ?? 'MEMBER'}
        </span>
      </div>

      {!isOwner && settings && (
        <div className="mb-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-900">
          You have {settings.role} access. Only shop owners can modify shop settings.
        </div>
      )}

      {error && (
        <div className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-800">
          {error}
        </div>
      )}
      {message && (
        <div className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-semibold text-emerald-800">
          {message}
        </div>
      )}

      <form onSubmit={handleSave} className="space-y-4">
        <div>
          <label className="mb-1 block text-xs font-bold text-stone-700">Shop Name</label>
          <input
            type="text"
            value={name}
            disabled={!isOwner || saving}
            onChange={(e) => setName(e.target.value)}
            required
            className="w-full rounded-xl border border-stone-300 px-3 py-2.5 text-sm disabled:bg-stone-100"
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-bold text-stone-700">Location</label>
          <input
            type="text"
            value={location}
            disabled={!isOwner || saving}
            onChange={(e) => setLocation(e.target.value)}
            className="w-full rounded-xl border border-stone-300 px-3 py-2.5 text-sm disabled:bg-stone-100"
          />
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs font-bold text-stone-700">Default Language</label>
            <select
              value={defaultLanguage}
              disabled={!isOwner || saving}
              onChange={(e) => setDefaultLanguage(e.target.value as R3SupportedLang)}
              className="w-full rounded-xl border border-stone-300 px-3 py-2.5 text-sm disabled:bg-stone-100"
            >
              <option value="en-IN">English (India)</option>
              <option value="hi-IN">Hindi (हिन्दी)</option>
              <option value="te-IN">Telugu (తెలుగు)</option>
              <option value="kn-IN">Kannada (ಕನ್ನಡ)</option>
              <option value="ta-IN">Tamil (தமிழ்)</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-stone-700">Timezone</label>
            <input
              type="text"
              value={timezone}
              disabled={!isOwner || saving}
              onChange={(e) => setTimezone(e.target.value)}
              className="w-full rounded-xl border border-stone-300 px-3 py-2.5 text-sm disabled:bg-stone-100"
            />
          </div>
        </div>
        {isOwner && (
          <button
            type="submit"
            disabled={saving}
            className="inline-flex min-h-[42px] items-center gap-2 rounded-xl bg-emerald-800 px-4 text-xs font-bold text-white hover:bg-emerald-900 disabled:opacity-60"
          >
            <Save className="h-4 w-4" />
            {saving ? 'Saving...' : 'Save Settings'}
          </button>
        )}
      </form>
    </div>
  );
}
