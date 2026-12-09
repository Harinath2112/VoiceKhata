import { Globe } from 'lucide-react';
import { R3_LANGUAGE_OPTIONS } from '../../types/auth';
import { useTranslation } from '../../hooks/useTranslation';
import type { SupportedLocale } from '../../i18n';

interface LanguageSelectorProps {
  compact?: boolean;
  className?: string;
  id?: string;
}

export function LanguageSelector({
  compact = false,
  className = '',
  id = 'vk-language-selector',
}: LanguageSelectorProps) {
  const { locale, setLocale, t } = useTranslation();

  return (
    <div className={`inline-flex items-center gap-1.5 ${className}`}>
      <Globe className="h-4 w-4 shrink-0 text-[#059669]" aria-hidden="true" />
      <label htmlFor={id} className="sr-only">
        {t('languages.selectorLabel')}
      </label>
      <select
        id={id}
        aria-label={t('languages.selectorLabel')}
        value={locale}
        onChange={(e) => setLocale(e.target.value as SupportedLocale)}
        className={`rounded-xl border border-slate-200 bg-white font-semibold text-[#0F172A] transition hover:border-[#059669] ${
          compact ? 'min-h-[36px] px-2 py-1 text-xs' : 'min-h-[40px] px-3 py-1.5 text-xs sm:text-sm'
        }`}
      >
        {R3_LANGUAGE_OPTIONS.map((opt) => (
          <option key={opt.code} value={opt.code}>
            {opt.nativeLabel}
          </option>
        ))}
      </select>
    </div>
  );
}
