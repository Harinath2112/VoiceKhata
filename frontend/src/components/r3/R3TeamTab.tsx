import { useCallback, useEffect, useState } from 'react';
import {
  Ban,
  CheckCircle2,
  Clock,
  RefreshCw,
  Search,
  ShieldCheck,
  UserCheck,
  UserPlus,
  UserX,
  Users,
} from 'lucide-react';
import { validateIndianMobileInput } from '../../services/authApi';
import { R3ApiError, r3Api } from '../../services/r3Api';
import type { R3TeamActivity, R3TeamOverview } from '../../types/r3';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
}

export function R3TeamTab({ accessToken, shopId, shopContextVersion }: Props) {
  const [overview, setOverview] = useState<R3TeamOverview | null>(null);
  const [activity, setActivity] = useState<R3TeamActivity[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Filters
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'ACTIVE' | 'REVOKED'>('ALL');

  // Invite form
  const [empName, setEmpName] = useState('');
  const [empPhone, setEmpPhone] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  // Deactivate confirmation modal/inline
  const [confirmDeactivateId, setConfirmDeactivateId] = useState<number | null>(null);

  const loadData = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [ov, act] = await Promise.all([
          r3Api.getTeamOverview(accessToken, signal),
          r3Api.getTeamActivity(accessToken, signal),
        ]);
        if (signal?.aborted || ov.shop_id !== shopId) return;
        setOverview(ov);
        setActivity(act);
      } catch (err) {
        if (signal?.aborted) return;
        setError(err instanceof R3ApiError ? err.detail : 'Failed to load team details.');
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [accessToken, shopId],
  );

  useEffect(() => {
    const controller = new AbortController();
    setConfirmDeactivateId(null);
    setNotice(null);
    void loadData(controller.signal);
    return () => controller.abort();
  }, [loadData, shopId]);

  const handleInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setNotice(null);
    setError(null);

    const cleanName = empName.trim().replace(/\s+/g, ' ');
    if (cleanName.length < 2) {
      setFormError('Employee name must be at least 2 characters.');
      return;
    }
    const phoneCheck = validateIndianMobileInput(empPhone);
    if (!phoneCheck.valid || !phoneCheck.normalized) {
      setFormError(phoneCheck.error ?? 'Enter a valid 10-digit Indian mobile number.');
      return;
    }

    setBusy(true);
    try {
      await r3Api.createInvitation(
        accessToken,
        { employee_name: cleanName, phone: phoneCheck.normalized, intended_role: 'EMPLOYEE' },
        { shopId, shopContextVersion },
      );
      setEmpName('');
      setEmpPhone('');
      setNotice(`Invitation sent to ${cleanName}.`);
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to create invitation.');
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (invitationId: number) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await r3Api.revokeInvitation(accessToken, invitationId, { shopId, shopContextVersion });
      setNotice('Invitation revoked.');
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to revoke invitation.');
    } finally {
      setBusy(false);
    }
  };

  const handleDeactivate = async (membershipId: number) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await r3Api.deactivateMember(accessToken, membershipId, { shopId, shopContextVersion });
      setConfirmDeactivateId(null);
      setNotice('Employee access deactivated immediately.');
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to deactivate member.');
    } finally {
      setBusy(false);
    }
  };

  const handleReactivate = async (membershipId: number) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await r3Api.reactivateMember(accessToken, membershipId, { shopId, shopContextVersion });
      setNotice('Employee access reactivated.');
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to reactivate member.');
    } finally {
      setBusy(false);
    }
  };

  const filteredMembers = (overview?.members ?? []).filter((m) => {
    if (statusFilter !== 'ALL' && m.status !== statusFilter) return false;
    const q = searchQuery.trim().toLowerCase();
    if (q && !m.display_name.toLowerCase().includes(q) && !m.masked_phone.toLowerCase().includes(q)) {
      return false;
    }
    return true;
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-extrabold text-stone-900">Team Management</h1>
          <p className="text-xs text-stone-500">
            Invite employees with their own mobile accounts and manage shop access.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadData()}
          className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-stone-300 bg-white px-3 text-xs font-bold text-stone-700 hover:bg-stone-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-800">
          {error}
        </div>
      )}
      {notice && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-semibold text-emerald-800">
          <CheckCircle2 className="h-4 w-4" />
          {notice}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>Total Members</span>
            <Users className="h-4 w-4 text-stone-600" />
          </div>
          <div className="mt-2 text-2xl font-black text-stone-900">
            {overview?.total_members ?? 0}
          </div>
        </div>
        <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>Active Members</span>
            <ShieldCheck className="h-4 w-4 text-emerald-700" />
          </div>
          <div className="mt-2 text-2xl font-black text-emerald-700">
            {overview?.active_members ?? 0}
          </div>
        </div>
        <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>Pending Invitations</span>
            <Clock className="h-4 w-4 text-amber-600" />
          </div>
          <div className="mt-2 text-2xl font-black text-amber-700">
            {overview?.pending_invitations ?? 0}
          </div>
        </div>
      </div>

      <form
        onSubmit={handleInvite}
        className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm"
      >
        <div className="mb-3 flex items-center gap-2">
          <UserPlus className="h-4 w-4 text-emerald-700" />
          <h2 className="text-sm font-extrabold text-stone-900">Invite Employee</h2>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <input
            type="text"
            placeholder="Employee display name *"
            value={empName}
            onChange={(e) => setEmpName(e.target.value)}
            required
            className="rounded-xl border border-stone-300 px-3 py-2 text-sm"
          />
          <input
            type="tel"
            placeholder="10-digit mobile number *"
            value={empPhone}
            onChange={(e) => setEmpPhone(e.target.value)}
            required
            className="rounded-xl border border-stone-300 px-3 py-2 text-sm"
          />
          <button
            type="submit"
            disabled={busy}
            className="inline-flex min-h-[40px] items-center justify-center gap-1.5 rounded-xl bg-emerald-800 px-4 text-xs font-bold text-white hover:bg-emerald-900 disabled:opacity-60"
          >
            <UserPlus className="h-3.5 w-3.5" />
            {busy ? 'Sending...' : 'Send Employee Invite'}
          </button>
        </div>
        {formError && <p className="mt-2 text-xs font-semibold text-rose-700">{formError}</p>}
      </form>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-extrabold text-stone-900">Team Members</h2>
            <div className="flex items-center gap-2">
              <div className="relative">
                <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-stone-400" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search..."
                  className="w-36 rounded-lg border border-stone-200 py-1.5 pl-8 pr-2 text-xs"
                />
              </div>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as 'ALL' | 'ACTIVE' | 'REVOKED')}
                className="rounded-lg border border-stone-200 px-2 py-1.5 text-xs font-semibold"
              >
                <option value="ALL">All</option>
                <option value="ACTIVE">Active</option>
                <option value="REVOKED">Deactivated</option>
              </select>
            </div>
          </div>

          {filteredMembers.length === 0 ? (
            <p className="py-6 text-center text-xs text-stone-500">No matching team members.</p>
          ) : (
            <ul className="divide-y divide-stone-100">
              {filteredMembers.map((m) => (
                <li key={m.membership_id} className="py-3 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <div className="font-bold text-stone-900">
                        {m.display_name}{' '}
                        <span className="ml-1 rounded-full bg-stone-100 px-2 py-0.5 text-[10px] font-extrabold text-stone-700">
                          {m.role}
                        </span>
                      </div>
                      <div className="text-[11px] text-stone-500">
                        {m.masked_phone} • Status:{' '}
                        <span
                          className={
                            m.status === 'ACTIVE'
                              ? 'font-bold text-emerald-700'
                              : 'font-bold text-rose-700'
                          }
                        >
                          {m.status}
                        </span>
                      </div>
                    </div>

                    {m.role === 'EMPLOYEE' && m.status === 'ACTIVE' && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setConfirmDeactivateId(m.membership_id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1 text-[11px] font-bold text-rose-700 hover:bg-rose-100"
                      >
                        <UserX className="h-3.5 w-3.5" />
                        Deactivate
                      </button>
                    )}

                    {m.role === 'EMPLOYEE' && m.status === 'REVOKED' && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleReactivate(m.membership_id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-bold text-emerald-800 hover:bg-emerald-100"
                      >
                        <UserCheck className="h-3.5 w-3.5" />
                        Reactivate
                      </button>
                    )}
                  </div>

                  {confirmDeactivateId === m.membership_id && (
                    <div className="mt-2 rounded-xl border border-amber-200 bg-amber-50 p-2.5">
                      <p className="font-semibold text-amber-950">
                        Revoke {m.display_name}&apos;s access to this shop immediately?
                      </p>
                      <div className="mt-2 flex gap-2">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleDeactivate(m.membership_id)}
                          className="rounded-lg bg-rose-700 px-3 py-1 font-bold text-white"
                        >
                          Confirm Deactivate
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmDeactivateId(null)}
                          className="rounded-lg border border-stone-300 bg-white px-3 py-1 font-bold text-stone-700"
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="space-y-6">
          <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
            <h2 className="mb-3 text-sm font-extrabold text-stone-900">Invitations</h2>
            {!overview || overview.invitations.length === 0 ? (
              <p className="py-6 text-center text-xs text-stone-500">No invitations sent yet.</p>
            ) : (
              <ul className="divide-y divide-stone-100">
                {overview.invitations.map((inv) => (
                  <li key={inv.id} className="flex items-center justify-between py-2.5 text-xs">
                    <div>
                      <div className="font-bold text-stone-900">{inv.employee_name}</div>
                      <div className="text-[11px] text-stone-500">
                        {inv.masked_phone} • {inv.status} • Expires{' '}
                        {new Date(inv.expires_at).toLocaleDateString()}
                      </div>
                    </div>
                    {inv.status === 'PENDING' && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleRevoke(inv.id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-stone-300 bg-white px-2.5 py-1 text-[11px] font-bold text-stone-700 hover:bg-stone-100"
                      >
                        <Ban className="h-3 w-3" />
                        Revoke
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
            <h2 className="mb-3 text-sm font-extrabold text-stone-900">Recent Team Activity</h2>
            {activity.length === 0 ? (
              <p className="py-4 text-center text-xs text-stone-500">No recent activity.</p>
            ) : (
              <ul className="divide-y divide-stone-100">
                {activity.slice(0, 10).map((ev) => (
                  <li key={ev.id} className="py-2 text-xs">
                    <div className="font-bold text-stone-800">{ev.action}</div>
                    <div className="text-[11px] text-stone-500">
                      By {ev.actor_name} • {new Date(ev.created_at).toLocaleString()}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
