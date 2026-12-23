import { detectSystemLanguage, isChineseDerivedLanguage } from '@/i18n';
import { reportPreview as render } from '@/notifications/reportPreview';

export { uiLanguage as catchPreviewLanguage } from '@/i18n';

// Match the host report renderer languages, independently of UI translations.
export function reportLanguage(preference?: string): 'zh-CN' | 'en-US' | 'neko' | 'lzh' {
  const configured = preference?.trim();
  const locale = !configured || configured === 'system' ? detectSystemLanguage() : configured;
  const code = locale.split(/[-_]/)[0].toLowerCase();
  if (code === 'neko' || code === 'lzh') return code;
  return isChineseDerivedLanguage(locale) ? 'zh-CN' : 'en-US';
}

export function reportPreview(
  language: string | undefined,
  detailLevel: 'compact' | 'detailed',
  includeFishingStats: boolean,
  event: 'tree' | 'progress' | 'failure' = 'failure',
) {
  return render(reportLanguage(language), detailLevel, includeFishingStats, event);
}
