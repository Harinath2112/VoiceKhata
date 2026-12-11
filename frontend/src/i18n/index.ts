import { en } from './translations/en';
import { hi } from './translations/hi';
import { kn } from './translations/kn';
import { ta } from './translations/ta';
import { te } from './translations/te';
import { normalizeLocale } from './formatters';
import type { SupportedLocale, TranslationDictionary, TranslationKey } from './types';

export type { SupportedLocale, TranslationDictionary, TranslationKey } from './types';
export {
  SUPPORTED_LOCALES,
  formatCurrencyPaise,
  formatDateLocalized,
  formatDateTimeLocalized,
  getPluralCategory,
  normalizeLocale,
} from './formatters';

export const TRANSLATIONS: Record<SupportedLocale, TranslationDictionary> = {
  'en-IN': en,
  'hi-IN': hi,
  'te-IN': te,
  'ta-IN': ta,
  'kn-IN': kn,
};

function getNestedValue(dict: TranslationDictionary, key: string): string | undefined {
  const parts = key.split('.');
  let current: unknown = dict;
  for (const part of parts) {
    if (current && typeof current === 'object' && part in (current as Record<string, unknown>)) {
      current = (current as Record<string, unknown>)[part];
    } else {
      return undefined;
    }
  }
  return typeof current === 'string' ? current : undefined;
}

export function interpolate(
  template: string,
  params?: Record<string, string | number>,
): string {
  if (!params) return template;
  return template.replace(/\{(\w+)\}/g, (_, token: string) =>
    token in params ? String(params[token]) : `{${token}}`,
  );
}

export function translate(
  locale: SupportedLocale | string,
  key: TranslationKey | string,
  params?: Record<string, string | number>,
): string {
  const safeLocale = normalizeLocale(locale);
  const raw =
    getNestedValue(TRANSLATIONS[safeLocale], key) ??
    getNestedValue(TRANSLATIONS['en-IN'], key) ??
    key;
  return interpolate(raw, params);
}

export function translateActivityAction(locale: SupportedLocale, action: string): string {
  const key = `activity.${action}`;
  const candidate = getNestedValue(TRANSLATIONS[normalizeLocale(locale)], key);
  if (candidate) return candidate;
  return action
    .toLowerCase()
    .split('_')
    .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : ''))
    .join(' ');
}

export function mapBackendErrorToMessage(
  locale: SupportedLocale,
  status: number | undefined,
  rawDetail?: string,
): string {
  const detail = (rawDetail ?? '').toLowerCase();

  if (status === 401) {
    if (detail.includes('recovery code')) {
      return translate(locale, 'errors.invalidRecoveryCode');
    }
    if (detail.includes('invalid mobile number or password') || detail.includes('current password is incorrect')) {
      return translate(locale, 'errors.invalidCredentials');
    }
    if (detail.includes('expired') || detail.includes('revoked') || detail.includes('invalidated')) {
      return translate(locale, 'errors.sessionExpired');
    }
    return translate(locale, 'errors.unauthorized');
  }
  if (status === 403) {
    if (detail.includes('registration code')) {
      return translate(locale, 'errors.invalidRegistrationCode');
    }
    if (detail.includes('invitation secret')) {
      return translate(locale, 'errors.invalidInvitationSecret');
    }
    if (detail.includes('invitation') && (detail.includes('expired') || detail.includes('revoked'))) {
      return translate(locale, 'errors.invitationExpired');
    }
    return translate(locale, 'errors.forbidden');
  }
  if (status === 404) return translate(locale, 'errors.notFound');
  if (status === 503) return translate(locale, 'errors.serviceBusy');
  if (status === 429) {
    const waitMatch = detail.match(/wait\s+(\d+)\s+seconds?/i);
    if (waitMatch) {
      return translate(locale, 'errors.rateLimitedCooldown', { seconds: waitMatch[1] });
    }
    return translate(locale, 'errors.rateLimited');
  }
  if (status === 422) return translate(locale, 'errors.validation');

  if (status === 409) {
    if (detail.includes('shop') && (detail.includes('context') || detail.includes('switched'))) {
      return translate(locale, 'errors.staleShopContext');
    }
    if (detail.includes('duplicate')) {
      return translate(locale, 'errors.duplicateTx');
    }
    if (detail.includes('exceed') || detail.includes('outstanding') || detail.includes('balance')) {
      return translate(locale, 'errors.overpayment');
    }
    if (detail.includes('expired') || detail.includes('cancelled') || detail.includes('confirmation')) {
      return translate(locale, 'errors.expiredConfirmation');
    }
    return translate(locale, 'errors.conflict');
  }

  if (status === 400) {
    if (detail.includes('password_too_short')) return translate(locale, 'errors.passwordTooShort');
    if (detail.includes('password_too_long')) return translate(locale, 'errors.passwordTooLong');
    if (detail.includes('password_confirmation_mismatch')) return translate(locale, 'errors.passwordMismatch');
    if (detail.includes('password_too_common')) return translate(locale, 'errors.passwordTooCommon');
    if (detail.includes('password_invalid_chars')) return translate(locale, 'errors.passwordInvalidChars');
    if (detail.includes('exceed') || detail.includes('outstanding') || detail.includes('overpayment')) {
      return translate(locale, 'errors.overpayment');
    }
    if (detail.includes('expired') || detail.includes('cancelled') || detail.includes('confirmation')) {
      return translate(locale, 'errors.expiredConfirmation');
    }
    return translate(locale, 'errors.validation');
  }

  if (status != null && status >= 500) {
    return translate(locale, 'errors.serverError');
  }

  if (detail.includes('failed to fetch') || detail.includes('network')) {
    return translate(locale, 'errors.network');
  }

  return translate(locale, 'errors.generic');
}

export function collectTranslationKeys(
  obj: unknown = TRANSLATIONS['en-IN'],
  prefix = '',
): string[] {
  if (!obj || typeof obj !== 'object') return [];
  const keys: string[] = [];
  for (const [k, v] of Object.entries(obj as Record<string, unknown>)) {
    const next = prefix ? `${prefix}.${k}` : k;
    if (typeof v === 'string') {
      keys.push(next);
    } else if (v && typeof v === 'object') {
      keys.push(...collectTranslationKeys(v, next));
    }
  }
  return keys.sort();
}
