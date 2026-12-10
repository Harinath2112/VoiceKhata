import type { ShopSummaryOut } from '../types/auth';
import type { R3Tab } from '../types/r3';

export type ShopRole = ShopSummaryOut['role'];

export type ModuleLoadMode = 'eager' | 'lazy';

const OWNER_ONLY_TABS: ReadonlySet<R3Tab> = new Set<R3Tab>(['reports', 'reminders', 'team']);
const LAZY_TABS: ReadonlySet<R3Tab> = new Set<R3Tab>([
  'customers',
  'reports',
  'reminders',
  'team',
  'settings',
]);

export function canRoleAccessTab(role: ShopRole, tab: R3Tab): boolean {
  if (OWNER_ONLY_TABS.has(tab)) {
    return role === 'OWNER';
  }
  return true;
}

export function getTabLoadMode(tab: R3Tab): ModuleLoadMode {
  return LAZY_TABS.has(tab) ? 'lazy' : 'eager';
}

export function sanitizeActiveTabForRole(role: ShopRole, currentTab: R3Tab): R3Tab {
  return canRoleAccessTab(role, currentTab) ? currentTab : 'dashboard';
}

export async function retryLazyImport<T>(
  loader: () => Promise<T>,
  attempt = 0,
): Promise<{ ok: true; module: T; attempt: number } | { ok: false; error: unknown; attempt: number }> {
  try {
    const mod = await loader();
    return { ok: true, module: mod, attempt };
  } catch (error) {
    return { ok: false, error, attempt };
  }
}

export function createLazyTabLoader<T>(loader: () => Promise<T>): () => Promise<T> {
  return async () => {
    const res = await retryLazyImport(loader);
    if (!res.ok) {
      throw res.error;
    }
    return res.module;
  };
}

export function isSummaryBoundToContext<T extends { shop_id: number }>(
  state: { shopId: number; shopContextVersion: number; data: T } | null,
  activeShopId: number,
  activeShopContextVersion: number,
): boolean {
  if (!state) return false;
  return (
    state.shopId === activeShopId &&
    state.shopContextVersion === activeShopContextVersion &&
    state.data.shop_id === activeShopId
  );
}

export type MobileNavPrimaryTarget = 'dashboard' | 'voice' | 'customers' | 'more';
export type MobileNavSecondaryTarget = 'reports' | 'reminders' | 'team' | 'settings';

const SECONDARY_TABS: ReadonlySet<R3Tab> = new Set<R3Tab>([
  'reports',
  'reminders',
  'team',
  'settings',
]);

export function resolveMobileNavHighlight(
  tab: R3Tab,
  role: ShopRole,
): {
  effectiveTab: R3Tab;
  primaryActiveTab: MobileNavPrimaryTarget;
  moreSubTab: MobileNavSecondaryTarget | null;
} {
  const effectiveTab = sanitizeActiveTabForRole(role, tab);
  if (SECONDARY_TABS.has(effectiveTab)) {
    return {
      effectiveTab,
      primaryActiveTab: 'more',
      moreSubTab: effectiveTab as MobileNavSecondaryTarget,
    };
  }
  return {
    effectiveTab,
    primaryActiveTab: effectiveTab as 'dashboard' | 'voice' | 'customers',
    moreSubTab: null,
  };
}
