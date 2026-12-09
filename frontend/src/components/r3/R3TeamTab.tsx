import { useCallback, useEffect, useState } from 'react';
import {
  Ban,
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
import { Avatar } from '../ui/Avatar';
import { Button } from '../ui/Button';
import { Card, SummaryCard } from '../ui/Card';
import {
  EmptyState,
  InlineBanner,
  PageHeader,
  SkeletonBlock,
} from '../ui/FeedbackStates';
import { ConfirmDialog } from '../ui/Modal';
import { AccountStatusBadge, RoleBadge } from '../ui/StatusBadge';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
}

function formatActivityLabel(action: string): string {
  const labels: Record<string, string> = {
    LOGIN_SUCCESS: 'Successful sign-in',
    REGISTER_SUCCESS: 'Shop registered',
    SHOP_SWITCHED: 'Switched active shop',
    EMPLOYEE_INVITE_CREATED: 'Employee invitation sent',
    INVITE_CREATED: 'Employee invitation sent',
    EMPLOYEE_INVITE_ACCEPTED: 'Employee joined shop',
    INVITE_ACCEPTED: 'Employee joined shop',
    EMPLOYEE_INVITE_REVOKED: 'Invitation revoked',
    INVITE_REVOKED: 'Invitation revoked',
    EMPLOYEE_REVOKED: 'Employee access deactivated',
    MEMBER_DEACTIVATED: 'Employee access deactivated',
    EMPLOYEE_REACTIVATED: 'Employee access reactivated',
    MEMBER_REACTIVATED: 'Employee access reactivated',
  };
  if (labels[action]) return labels[action];
  return action
    .toLowerCase()
    .split('_')
    .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : ''))
    .join(' ');
}

export function R3TeamTab({ accessToken, shopId, shopContextVersion }: Props) {
  const [overview, setOverview] = useState<R3TeamOverview | null>(null);
  const [activity, setActivity] = useState<R3TeamActivity[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'ACTIVE' | 'REVOKED'>('ALL');

  const [empName, setEmpName] = useState('');
  const [empPhone, setEmpPhone] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const [confirmTarget, setConfirmTarget] = useState<{ id: number; name: string } | null>(null);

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
    setConfirmTarget(null);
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

  const handleDeactivate = async () => {
    if (!confirmTarget) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await r3Api.deactivateMember(accessToken, confirmTarget.id, { shopId, shopContextVersion });
      setConfirmTarget(null);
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
      <PageHeader
        title="Team Management"
        subtitle="Invite employees with independent mobile accounts and manage shop permissions."
        actions={
          <Button type="button" variant="outline" size="sm" onClick={() => void loadData()}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
        }
      />

      {error && <InlineBanner tone="error" message={error} />}
      {notice && <InlineBanner tone="success" message={notice} />}

      {loading && !overview ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <SkeletonBlock className="h-24" />
          <SkeletonBlock className="h-24" />
          <SkeletonBlock className="h-24" />
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <SummaryCard
            label="Total Members"
            value={overview?.total_members ?? 0}
            tone="slate"
            icon={<Users className="h-4 w-4" />}
          />
          <SummaryCard
            label="Active Members"
            value={overview?.active_members ?? 0}
            tone="emerald"
            icon={<ShieldCheck className="h-4 w-4" />}
          />
          <SummaryCard
            label="Pending Invitations"
            value={overview?.pending_invitations ?? 0}
            tone="amber"
            icon={<Clock className="h-4 w-4" />}
          />
        </div>
      )}

      <Card className="p-5">
        <form onSubmit={handleInvite}>
          <div className="mb-3 flex items-center gap-2">
            <UserPlus className="h-4 w-4 text-[#059669]" />
            <h2 className="text-sm font-semibold text-[#0F172A]">Invite Employee</h2>
          </div>
          <div className="grid grid-cols-1 items-end gap-3 sm:grid-cols-3">
            <div>
              <label htmlFor="invite-emp-name" className="mb-1 block text-xs font-semibold text-[#0F172A]">
                Employee Name *
              </label>
              <input
                id="invite-emp-name"
                type="text"
                placeholder="e.g. Ravi Teja"
                value={empName}
                onChange={(e) => setEmpName(e.target.value)}
                required
                className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
              />
            </div>
            <div>
              <label htmlFor="invite-emp-phone" className="mb-1 block text-xs font-semibold text-[#0F172A]">
                Mobile Number *
              </label>
              <input
                id="invite-emp-phone"
                type="tel"
                placeholder="10-digit mobile number"
                value={empPhone}
                onChange={(e) => setEmpPhone(e.target.value)}
                required
                className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
              />
            </div>
            <Button type="submit" loading={busy}>
              <UserPlus className="h-4 w-4" />
              Send Employee Invite
            </Button>
          </div>
          {formError && <p className="mt-2 text-xs font-semibold text-red-700">{formError}</p>}
        </form>
      </Card>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card className="p-5">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-[#0F172A]">Team Members</h2>
            <div className="flex items-center gap-2">
              <div className="relative">
                <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[#64748B]" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search..."
                  className="w-36 rounded-xl border border-slate-200 bg-[#F8FAF9] py-1.5 pl-8 pr-2 text-xs"
                />
              </div>
              <select
                aria-label="Filter team status"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as 'ALL' | 'ACTIVE' | 'REVOKED')}
                className="rounded-xl border border-slate-200 bg-[#F8FAF9] px-2.5 py-1.5 text-xs font-semibold"
              >
                <option value="ALL">All</option>
                <option value="ACTIVE">Active</option>
                <option value="REVOKED">Deactivated</option>
              </select>
            </div>
          </div>

          {filteredMembers.length === 0 ? (
            <EmptyState
              icon={<Users className="h-5 w-5" />}
              title="No matching team members"
              description="Try clearing your search or invite an employee above."
            />
          ) : (
            <ul className="divide-y divide-slate-100">
              {filteredMembers.map((m) => (
                <li key={m.membership_id} className="flex items-center justify-between gap-3 py-3">
                  <div className="flex min-w-0 items-center gap-3">
                    <Avatar name={m.display_name} size="sm" />
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate text-sm font-bold text-[#0F172A]">
                          {m.display_name}
                        </span>
                        <RoleBadge role={m.role} />
                      </div>
                      <div className="mt-0.5 flex items-center gap-2 text-[11px] text-[#64748B]">
                        <span>{m.masked_phone}</span>
                        <AccountStatusBadge status={m.status} />
                      </div>
                    </div>
                  </div>

                  {m.role === 'EMPLOYEE' && m.status === 'ACTIVE' && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={busy}
                      onClick={() =>
                        setConfirmTarget({ id: m.membership_id, name: m.display_name })
                      }
                      className="border-rose-200 text-rose-700 hover:bg-rose-50"
                    >
                      <UserX className="h-3.5 w-3.5" />
                      Deactivate
                    </Button>
                  )}

                  {m.role === 'EMPLOYEE' && m.status === 'REVOKED' && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={busy}
                      onClick={() => void handleReactivate(m.membership_id)}
                      className="border-emerald-200 text-[#064E3B] hover:bg-[#D1FAE5]/50"
                    >
                      <UserCheck className="h-3.5 w-3.5" />
                      Reactivate
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>

        <div className="space-y-6">
          <Card className="p-5">
            <h2 className="mb-3 text-sm font-semibold text-[#0F172A]">Invitations</h2>
            {!overview || overview.invitations.length === 0 ? (
              <p className="py-6 text-center text-xs text-[#64748B]">No invitations sent yet.</p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {overview.invitations.map((inv) => (
                  <li key={inv.id} className="flex items-center justify-between gap-2 py-2.5 text-xs">
                    <div>
                      <div className="font-bold text-[#0F172A]">{inv.employee_name}</div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-[#64748B]">
                        <span>{inv.masked_phone}</span>
                        <AccountStatusBadge status={inv.status} />
                        <span>Expires {new Date(inv.expires_at).toLocaleDateString()}</span>
                      </div>
                    </div>
                    {inv.status === 'PENDING' && (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={busy}
                        onClick={() => void handleRevoke(inv.id)}
                      >
                        <Ban className="h-3 w-3" />
                        Revoke
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card className="p-5">
            <h2 className="mb-3 text-sm font-semibold text-[#0F172A]">Recent Team Activity</h2>
            {activity.length === 0 ? (
              <p className="py-4 text-center text-xs text-[#64748B]">No recent activity.</p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {activity.slice(0, 10).map((ev) => (
                  <li key={ev.id} className="py-2.5 text-xs">
                    <div className="font-semibold text-[#0F172A]">{formatActivityLabel(ev.action)}</div>
                    <div className="text-xs text-[#475569]">
                      By {ev.actor_name} • {new Date(ev.created_at).toLocaleString()}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      </div>

      <ConfirmDialog
        open={confirmTarget !== null}
        title="Deactivate Employee Access?"
        description={`Revoke ${confirmTarget?.name ?? 'this employee'}'s access to this shop immediately? Existing transactions and attribution will remain intact.`}
        confirmLabel="Deactivate Access"
        danger
        loading={busy}
        onConfirm={() => void handleDeactivate()}
        onCancel={() => setConfirmTarget(null)}
      />
    </div>
  );
}
