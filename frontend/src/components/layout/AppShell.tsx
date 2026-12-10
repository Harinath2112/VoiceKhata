import { useState, type ReactNode } from 'react';
import {
  BarChart3,
  BellRing,
  ChevronDown,
  LayoutDashboard,
  LogOut,
  Menu,
  Mic,
  Settings,
  Store,
  Users,
  UsersRound,
  X,
} from 'lucide-react';
import type { ShopSummaryOut, UserOut } from '../../types/auth';
import type { R3Tab } from '../../types/r3';
import { useTranslation } from '../../hooks/useTranslation';
import { resolveMobileNavHighlight } from '../../utils/tabModules';
import { BrandLogo } from '../ui/BrandLogo';
import { LanguageSelector } from '../ui/LanguageSelector';
import { RoleBadge } from '../ui/StatusBadge';

interface AppShellProps {
  activeTab: R3Tab;
  onSelectTab: (tab: R3Tab) => void;
  user: UserOut | null;
  shops: ShopSummaryOut[];
  activeShop: ShopSummaryOut;
  onSelectShop: (shopId: number) => void;
  onLogout: () => void;
  children: ReactNode;
}

export function AppShell({
  activeTab,
  onSelectTab,
  user,
  shops,
  activeShop,
  onSelectShop,
  onLogout,
  children,
}: AppShellProps) {
  const { t } = useTranslation();
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);

  const isOwner = activeShop.role === 'OWNER';
  const navHighlight = resolveMobileNavHighlight(activeTab, activeShop.role);
  const resolvedTab = navHighlight.effectiveTab;
  const mobileNavBaseClass =
    'flex min-h-[48px] flex-col items-center justify-center gap-0.5 rounded-2xl text-[11px] transition motion-reduce:transition-none';
  const mobileNavActiveClass =
    'bg-[#064E3B] font-bold text-white shadow-md ring-2 ring-[#059669]/30';
  const mobileNavInactiveClass =
    'bg-transparent font-medium text-[#475569] hover:bg-slate-100';

  const navItems: Array<{ id: R3Tab; label: string; Icon: typeof LayoutDashboard }> = [
    { id: 'dashboard', label: t('nav.home'), Icon: LayoutDashboard },
    { id: 'voice', label: t('nav.voice'), Icon: Mic },
    { id: 'customers', label: t('nav.customers'), Icon: Users },
    ...(isOwner
      ? [
          { id: 'reports' as const, label: t('nav.reports'), Icon: BarChart3 },
          { id: 'reminders' as const, label: t('nav.reminders'), Icon: BellRing },
          { id: 'team' as const, label: t('nav.team'), Icon: UsersRound },
        ]
      : []),
    { id: 'settings', label: t('nav.settings'), Icon: Settings },
  ];

  // Primary mobile bottom bar items (Home, Voice, Customers, More/Settings)
  const mobilePrimary: Array<{ id: R3Tab; label: string; Icon: typeof LayoutDashboard }> = [
    { id: 'dashboard', label: t('nav.home'), Icon: LayoutDashboard },
    { id: 'voice', label: t('nav.voice'), Icon: Mic },
    { id: 'customers', label: t('nav.customers'), Icon: Users },
  ];

  return (
    <div className="min-h-screen bg-[#F8FAF9] text-[#0F172A] lg:flex">
      {/* Desktop Left Sidebar */}
      <aside className="hidden lg:sticky lg:top-0 lg:flex lg:h-screen lg:w-72 lg:shrink-0 lg:flex-col lg:border-r lg:border-slate-200 lg:bg-white">
        <div className="border-b border-slate-100 px-5 py-5">
          <BrandLogo />
        </div>

        <div className="border-b border-slate-100 bg-[#F8FAF9]/70 px-4 py-4">
          <div className="flex items-start justify-between gap-2.5">
            <div className="min-w-0 flex-1">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[#475569]">
                {t('nav.activeShop')}
              </div>
              <div className="mt-0.5 line-clamp-2 text-[15px] font-semibold leading-snug text-[#0F172A]">
                {activeShop.name}
              </div>
              {activeShop.location && (
                <div className="mt-0.5 truncate text-xs text-[#475569]">{activeShop.location}</div>
              )}
            </div>
            <RoleBadge role={activeShop.role} />
          </div>
          {shops.length > 1 && (
            <div className="mt-3">
              <label htmlFor="desktop-shop-switch" className="sr-only">
                {t('nav.switchShop')}
              </label>
              <select
                id="desktop-shop-switch"
                value={activeShop.id}
                onChange={(e) => onSelectShop(Number(e.target.value))}
                className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-[#0F172A] shadow-sm"
              >
                {shops.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} ({s.role === 'OWNER' ? t('common.owner') : t('common.employee')})
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        <nav aria-label={t('nav.primaryNavLabel')} className="flex-1 space-y-1.5 px-3 py-4">
          {navItems.map(({ id, label, Icon }) => {
            const active = resolvedTab === id;
            return (
              <button
                key={id}
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => onSelectTab(id)}
                className={`flex min-h-[44px] w-full items-center gap-3 rounded-xl px-3.5 py-2.5 text-[14px] transition ${
                  active
                    ? 'bg-[#064E3B] font-semibold text-white shadow-sm'
                    : 'font-medium text-[#475569] hover:bg-slate-100 hover:text-[#0F172A]'
                }`}
              >
                <Icon className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />
                <span className="truncate">{label}</span>
              </button>
            );
          })}
        </nav>

        <div className="space-y-3 border-t border-slate-100 p-4">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold text-[#475569]">{t('languages.selectorLabel')}</span>
            <LanguageSelector compact id="desktop-sidebar-language" />
          </div>
          <div className="rounded-xl border border-slate-200/80 bg-[#F8FAF9] p-3.5">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#D1FAE5] text-xs font-semibold text-[#064E3B]">
                {(user?.display_name ?? 'M').slice(0, 2).toUpperCase()}
              </div>
              <div className="min-w-0 flex-1">
                <div className="truncate text-[13px] font-semibold text-[#0F172A]">
                  {user?.display_name ?? 'Merchant'}
                </div>
                <div className="text-xs font-normal text-[#475569]">{user?.masked_phone}</div>
              </div>
            </div>
            <button
              type="button"
              onClick={onLogout}
              className="mt-3 inline-flex min-h-[36px] w-full items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 transition hover:bg-rose-50"
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              {t('nav.signOut')}
            </button>
          </div>
        </div>
      </aside>

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Mobile Compact Top Header */}
        <header className="sticky top-0 z-30 border-b border-slate-200/90 bg-white/95 backdrop-blur lg:hidden">
          <div className="flex items-center justify-between gap-2 px-4 py-2.5">
            <div className="flex min-w-0 items-center gap-2.5">
              <BrandLogo compact />
              <div className="min-w-0">
                <div className="truncate text-sm font-semibold text-[#0F172A]">
                  {activeShop.name}
                </div>
                <div className="text-[11px] font-semibold text-[#059669]">
                  {activeShop.role === 'OWNER' ? t('common.owner') : t('common.employee')}
                </div>
              </div>
            </div>

            <div className="relative">
              <button
                type="button"
                onClick={() => setAccountMenuOpen((prev) => !prev)}
                aria-expanded={accountMenuOpen}
                className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-slate-200 bg-[#F8FAF9] px-2.5 text-xs font-bold text-[#0F172A]"
              >
                <Store className="h-3.5 w-3.5 text-[#059669]" />
                <span className="max-w-[90px] truncate">{user?.masked_phone}</span>
                <ChevronDown className="h-3.5 w-3.5 text-[#64748B]" />
              </button>

              {accountMenuOpen && (
                <div className="absolute right-0 mt-2 w-64 rounded-2xl border border-slate-200 bg-white p-2 shadow-xl">
                  <div className="border-b border-slate-100 px-3 py-2 text-xs">
                    <div className="font-semibold text-[#0F172A]">{user?.display_name}</div>
                    <div className="text-[#64748B]">{user?.masked_phone}</div>
                  </div>
                  {shops.length > 1 && (
                    <div className="border-b border-slate-100 py-1.5">
                      <div className="px-3 py-1 text-[10px] font-bold uppercase tracking-wider text-[#64748B]">
                        {t('nav.switchShop')}
                      </div>
                      {shops.map((s) => (
                        <button
                          key={s.id}
                          type="button"
                          onClick={() => {
                            setAccountMenuOpen(false);
                            onSelectShop(s.id);
                          }}
                          className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-xs font-semibold ${
                            s.id === activeShop.id
                              ? 'bg-[#D1FAE5]/60 text-[#064E3B]'
                              : 'text-[#0F172A] hover:bg-slate-50'
                          }`}
                        >
                          <span className="truncate">{s.name}</span>
                          <span className="text-[10px] font-bold text-[#64748B]">{s.role}</span>
                        </button>
                      ))}
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      setAccountMenuOpen(false);
                      onLogout();
                    }}
                    className="mt-1 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs font-bold text-rose-700 hover:bg-rose-50"
                  >
                    <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                    {t('nav.signOut')}
                  </button>
                </div>
              )}
            </div>
          </div>
        </header>

        {/* Primary Content */}
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-5 pb-24 sm:px-6 lg:px-8 lg:py-8 lg:pb-12">
          <div className="vk-animate-in">{children}</div>
        </main>
      </div>

      {/* Mobile Bottom Navigation */}
      <nav
        aria-label={t('nav.mobileNavLabel')}
        className="pb-safe fixed inset-x-0 bottom-0 z-30 border-t border-slate-200 bg-white/95 px-2 pt-1.5 backdrop-blur lg:hidden"
      >
        <div className="mx-auto grid max-w-md grid-cols-4 items-center gap-1">
          {mobilePrimary.map(({ id, label, Icon }) => {
            const active = navHighlight.primaryActiveTab === id;
            return (
              <button
                key={id}
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => {
                  setMoreOpen(false);
                  onSelectTab(id);
                }}
                className={`${mobileNavBaseClass} ${
                  active ? mobileNavActiveClass : mobileNavInactiveClass
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                <span>{label}</span>
              </button>
            );
          })}

          <button
            type="button"
            onClick={() => setMoreOpen((prev) => !prev)}
            aria-expanded={moreOpen}
            aria-current={navHighlight.primaryActiveTab === 'more' ? 'page' : undefined}
            className={`${mobileNavBaseClass} ${
              navHighlight.primaryActiveTab === 'more'
                ? mobileNavActiveClass
                : mobileNavInactiveClass
            }`}
          >
            {moreOpen ? <X className="h-4 w-4" aria-hidden="true" /> : <Menu className="h-4 w-4" aria-hidden="true" />}
            <span>{t('nav.more')}</span>
          </button>
        </div>

        {moreOpen && (
          <div className="mx-auto mt-2 mb-1 max-w-md space-y-2 rounded-2xl border border-slate-200 bg-white p-2.5 shadow-xl">
            <div className="flex items-center justify-between rounded-xl bg-[#F8FAF9] px-3 py-2">
              <span className="text-xs font-semibold text-[#475569]">{t('languages.selectorLabel')}</span>
              <LanguageSelector compact id="mobile-more-language" />
            </div>
            <div className="grid grid-cols-3 gap-1.5">
              {isOwner && (
                <button
                  type="button"
                  aria-current={navHighlight.moreSubTab === 'reports' ? 'page' : undefined}
                  onClick={() => {
                    setMoreOpen(false);
                    onSelectTab('reports');
                  }}
                  className={`flex min-h-[44px] flex-col items-center justify-center gap-1 rounded-xl p-2 text-xs font-bold transition ${
                    navHighlight.moreSubTab === 'reports'
                      ? 'bg-[#064E3B] text-white shadow-sm'
                      : 'bg-[#F8FAF9] text-[#0F172A] hover:bg-[#D1FAE5]/60'
                  }`}
                >
                  <BarChart3 className={`h-4 w-4 ${navHighlight.moreSubTab === 'reports' ? 'text-white' : 'text-[#059669]'}`} aria-hidden="true" />
                  {t('nav.reports')}
                </button>
              )}
              {isOwner && (
                <button
                  type="button"
                  aria-current={navHighlight.moreSubTab === 'reminders' ? 'page' : undefined}
                  onClick={() => {
                    setMoreOpen(false);
                    onSelectTab('reminders');
                  }}
                  className={`flex min-h-[44px] flex-col items-center justify-center gap-1 rounded-xl p-2 text-xs font-bold transition ${
                    navHighlight.moreSubTab === 'reminders'
                      ? 'bg-[#064E3B] text-white shadow-sm'
                      : 'bg-[#F8FAF9] text-[#0F172A] hover:bg-[#D1FAE5]/60'
                  }`}
                >
                  <BellRing className={`h-4 w-4 ${navHighlight.moreSubTab === 'reminders' ? 'text-white' : 'text-[#059669]'}`} aria-hidden="true" />
                  {t('nav.reminders')}
                </button>
              )}
              {isOwner && (
                <button
                  type="button"
                  aria-current={navHighlight.moreSubTab === 'team' ? 'page' : undefined}
                  onClick={() => {
                    setMoreOpen(false);
                    onSelectTab('team');
                  }}
                  className={`flex min-h-[44px] flex-col items-center justify-center gap-1 rounded-xl p-2 text-xs font-bold transition ${
                    navHighlight.moreSubTab === 'team'
                      ? 'bg-[#064E3B] text-white shadow-sm'
                      : 'bg-[#F8FAF9] text-[#0F172A] hover:bg-[#D1FAE5]/60'
                  }`}
                >
                  <UsersRound className={`h-4 w-4 ${navHighlight.moreSubTab === 'team' ? 'text-white' : 'text-[#059669]'}`} aria-hidden="true" />
                  {t('nav.team')}
                </button>
              )}
              <button
                type="button"
                aria-current={navHighlight.moreSubTab === 'settings' ? 'page' : undefined}
                onClick={() => {
                  setMoreOpen(false);
                  onSelectTab('settings');
                }}
                className={`flex min-h-[44px] flex-col items-center justify-center gap-1 rounded-xl p-2 text-xs font-bold transition ${
                  navHighlight.moreSubTab === 'settings'
                    ? 'bg-[#064E3B] text-white shadow-sm'
                    : 'bg-[#F8FAF9] text-[#0F172A] hover:bg-[#D1FAE5]/60'
                }`}
              >
                <Settings className={`h-4 w-4 ${navHighlight.moreSubTab === 'settings' ? 'text-white' : 'text-[#059669]'}`} aria-hidden="true" />
                {t('nav.settings')}
              </button>
            </div>
          </div>
        )}
      </nav>
    </div>
  );
}
