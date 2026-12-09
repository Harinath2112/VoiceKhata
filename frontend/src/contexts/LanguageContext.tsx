import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import {
  SUPPORTED_LOCALES,
  formatCurrencyPaise,
  formatDateLocalized,
  formatDateTimeLocalized,
  mapBackendErrorToMessage,
  normalizeLocale,
  translate,
  translateActivityAction,
  type SupportedLocale,
  type TranslationKey,
} from '../i18n';

const STORAGE_PREFIX = 'vk_ui_lang';

export function getLanguageStorageKey(userId?: number | null): string {
  return userId != null ? `${STORAGE_PREFIX}:user:${userId}` : `${STORAGE_PREFIX}:anon`;
}

export function readPersistedLocale(userId?: number | null): SupportedLocale | null {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null;
    const raw = window.localStorage.getItem(getLanguageStorageKey(userId));
    if (!raw) return null;
    if ((SUPPORTED_LOCALES as readonly string[]).includes(raw)) {
      return raw as SupportedLocale;
    }
    return null;
  } catch {
    return null;
  }
}

export function writePersistedLocale(locale: SupportedLocale, userId?: number | null): void {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return;
    window.localStorage.setItem(getLanguageStorageKey(userId), locale);
  } catch {
    // Ignore storage quota or private-mode restrictions
  }
}

export function resolveInitialLocale(params: {
  userId?: number | null;
  userPreferredLanguage?: string | null;
  shopDefaultLanguage?: string | null;
  browserLocale?: string | null;
}): SupportedLocale {
  const persisted = readPersistedLocale(params.userId);
  if (persisted) return persisted;

  if (params.userPreferredLanguage && (SUPPORTED_LOCALES as readonly string[]).includes(params.userPreferredLanguage)) {
    return params.userPreferredLanguage as SupportedLocale;
  }
  if (params.shopDefaultLanguage && (SUPPORTED_LOCALES as readonly string[]).includes(params.shopDefaultLanguage)) {
    return params.shopDefaultLanguage as SupportedLocale;
  }
  if (params.browserLocale) {
    return normalizeLocale(params.browserLocale);
  }
  return 'en-IN';
}

export interface LanguageContextValue {
  locale: SupportedLocale;
  setLocale: (next: SupportedLocale) => void;
  t: (key: TranslationKey | string, params?: Record<string, string | number>) => string;
  formatCurrency: (paise: number) => string;
  formatDate: (iso: string) => string;
  formatDateTime: (iso: string) => string;
  translateActivity: (action: string) => string;
  mapError: (status: number | undefined, rawDetail?: string) => string;
}

const LanguageContext = createContext<LanguageContextValue | null>(null);

interface LanguageProviderProps {
  userId?: number | null;
  userPreferredLanguage?: string | null;
  shopDefaultLanguage?: string | null;
  children: ReactNode;
}

export function LanguageProvider({
  userId = null,
  userPreferredLanguage = null,
  shopDefaultLanguage = null,
  children,
}: LanguageProviderProps) {
  const [explicitForUser, setExplicitForUser] = useState<{
    scope: string;
    locale: SupportedLocale;
  } | null>(null);

  const scopeKey = getLanguageStorageKey(userId);
  const browserLang =
    typeof navigator !== 'undefined' ? navigator.language : 'en-IN';

  const locale: SupportedLocale = useMemo(() => {
    if (explicitForUser && explicitForUser.scope === scopeKey) {
      return explicitForUser.locale;
    }
    return resolveInitialLocale({
      userId,
      userPreferredLanguage,
      shopDefaultLanguage,
      browserLocale: browserLang,
    });
  }, [explicitForUser, scopeKey, userId, userPreferredLanguage, shopDefaultLanguage, browserLang]);

  useEffect(() => {
    if (typeof document !== 'undefined') {
      document.documentElement.lang = locale;
      document.documentElement.dir = 'ltr';
    }
  }, [locale]);

  const setLocale = useCallback(
    (next: SupportedLocale) => {
      const safe = normalizeLocale(next);
      writePersistedLocale(safe, userId);
      setExplicitForUser({ scope: scopeKey, locale: safe });
    },
    [userId, scopeKey],
  );

  const value = useMemo<LanguageContextValue>(
    () => ({
      locale,
      setLocale,
      t: (key, params) => translate(locale, key, params),
      formatCurrency: (paise) => formatCurrencyPaise(paise, locale),
      formatDate: (iso) => formatDateLocalized(iso, locale),
      formatDateTime: (iso) => formatDateTimeLocalized(iso, locale),
      translateActivity: (action) => translateActivityAction(locale, action),
      mapError: (status, rawDetail) => mapBackendErrorToMessage(locale, status, rawDetail),
    }),
    [locale, setLocale],
  );

  return <LanguageContext.Provider value={value}>{children}</LanguageContext.Provider>;
}

export function useLanguageContext(): LanguageContextValue {
  const ctx = useContext(LanguageContext);
  if (!ctx) {
    throw new Error('useLanguageContext must be used inside LanguageProvider.');
  }
  return ctx;
}
