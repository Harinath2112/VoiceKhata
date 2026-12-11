import type { SupportedLocale } from './types';

export const SUPPORTED_LOCALES: readonly SupportedLocale[] = [
  'en-IN',
  'hi-IN',
  'te-IN',
  'ta-IN',
  'kn-IN',
];

export function normalizeLocale(input: string | null | undefined): SupportedLocale {
  if (!input) return 'en-IN';
  const cleaned = input.trim();
  if ((SUPPORTED_LOCALES as readonly string[]).includes(cleaned)) {
    return cleaned as SupportedLocale;
  }
  const lower = cleaned.toLowerCase();
  if (lower.startsWith('hi')) return 'hi-IN';
  if (lower.startsWith('te')) return 'te-IN';
  if (lower.startsWith('ta')) return 'ta-IN';
  if (lower.startsWith('kn')) return 'kn-IN';
  return 'en-IN';
}

export function formatCurrencyPaise(paise: number, locale: SupportedLocale = 'en-IN'): string {
  if (!Number.isFinite(paise) || !Number.isInteger(paise) || !Number.isSafeInteger(paise)) {
    return '—';
  }
  const safePaise = paise;
  const sign = safePaise < 0 ? '-' : '';
  const absPaise = Math.abs(safePaise);
  const wholeRupees = Math.floor(absPaise / 100);
  const remPaise = absPaise % 100;
  const fracSuffix = remPaise !== 0 ? `.${String(remPaise).padStart(2, '0')}` : '';
  try {
    const formattedWhole = new Intl.NumberFormat(locale, {
      style: 'currency',
      currency: 'INR',
      minimumFractionDigits: 0,
      maximumFractionDigits: 0,
    }).format(wholeRupees);
    return `${sign}${formattedWhole}${fracSuffix}`;
  } catch {
    return `${sign}₹${wholeRupees.toLocaleString('en-IN')}${fracSuffix}`;
  }
}

export function formatDateLocalized(iso: string, locale: SupportedLocale = 'en-IN'): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(locale, {
      day: '2-digit',
      month: 'short',
      year: 'numeric',
    }).format(d);
  } catch {
    return d.toLocaleDateString('en-IN');
  }
}

export function formatDateTimeLocalized(iso: string, locale: SupportedLocale = 'en-IN'): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(locale, {
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
    }).format(d);
  } catch {
    return d.toLocaleString('en-IN');
  }
}

export function getPluralCategory(count: number, locale: SupportedLocale = 'en-IN'): 'one' | 'other' {
  try {
    const pr = new Intl.PluralRules(locale);
    return pr.select(Math.abs(count)) === 'one' ? 'one' : 'other';
  } catch {
    return Math.abs(count) === 1 ? 'one' : 'other';
  }
}
