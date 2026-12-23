import { afterEach, describe, expect, it, vi } from 'vitest';
import i18n, {
  detectSystemLanguage,
  getInterfaceLangKey,
  getStoredLanguagePreference,
  getSupportedLanguages,
  intlLocale,
  isChineseDerivedLanguage,
  resolveLanguagePreference,
  setLanguage,
  SUPPORTED_LANGUAGES,
  uiLanguage,
} from '@/i18n';
import { lookupInterfaceI18n } from '@/stores/app/interfaceI18n';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('uiLanguage', () => {
  it('returns exact supported tags unchanged', () => {
    expect(uiLanguage('zh-TW')).toBe('zh-TW');
    expect(uiLanguage('vi-VN')).toBe('vi-VN');
    expect(uiLanguage('neko')).toBe('neko');
    expect(uiLanguage('lzh')).toBe('lzh');
    expect(uiLanguage()).toBe('en-US');
  });

  it('maps language prefixes to a supported tag', () => {
    expect(uiLanguage('zh')).toBe('zh-CN');
    expect(uiLanguage('en')).toBe('en-US');
    expect(uiLanguage('vi')).toBe('vi-VN');
    expect(uiLanguage('ja-JP-u-ca-japanese')).toBe('ja-JP');
  });

  it('falls back to en-US for unknown tags', () => {
    expect(uiLanguage('fr-FR')).toBe('en-US');
    expect(uiLanguage('pt')).toBe('en-US');
  });

  it('follows the host language for empty and system values', () => {
    vi.stubGlobal('navigator', { languages: ['ja-JP'], language: 'ja-JP' });
    expect(uiLanguage(null)).toBe('ja-JP');
    expect(uiLanguage('system')).toBe('ja-JP');
    vi.stubGlobal('navigator', { languages: ['pt-BR', 'en-US'], language: 'pt-BR' });
    expect(uiLanguage(undefined)).toBe('en-US');
  });

  it('prefers an exact later candidate over an earlier prefix match', () => {
    vi.stubGlobal('navigator', { languages: ['zh-HK', 'zh-TW'], language: 'zh-HK' });
    expect(detectSystemLanguage()).toBe('zh-TW');
    vi.stubGlobal('navigator', { languages: ['zh-Hant-TW', 'zh-TW'], language: 'zh-Hant-TW' });
    expect(detectSystemLanguage()).toBe('zh-TW');
  });

  it('does not auto-detect neko or lzh from system language preferences', () => {
    vi.stubGlobal('navigator', { languages: ['neko', 'lzh'], language: 'neko' });
    expect(detectSystemLanguage()).toBe('en-US');
  });
});

describe('locale helpers', () => {
  it('treats Simplified/Traditional Chinese and neko/lzh as Chinese-derived languages', () => {
    for (const language of ['zh-CN', 'zh-TW', 'neko', 'lzh']) {
      expect(isChineseDerivedLanguage(language), language).toBe(true);
    }
    for (const language of ['en-US', 'ja-JP', 'ko-KR', 'vi-VN']) {
      expect(isChineseDerivedLanguage(language), language).toBe(false);
    }
  });

  it('maps neko and lzh to a standard Intl locale', () => {
    expect(intlLocale('neko')).toBe('zh-CN');
    expect(intlLocale('lzh')).toBe('zh-CN');
    expect(intlLocale('zh-TW')).toBe('zh-TW');
    expect(intlLocale('en-US')).toBe('en-US');
    expect(() => new Intl.DateTimeFormat(intlLocale('neko'))).not.toThrow();
    expect(() => new Intl.DateTimeFormat(intlLocale('lzh'))).not.toThrow();
  });

  it('maps the active neko and lzh interface to a standard Intl locale', () => {
    const previous = uiLanguage(i18n.language);
    setLanguage('neko');
    expect(intlLocale()).toBe('zh-CN');
    setLanguage('lzh');
    expect(intlLocale()).toBe('zh-CN');
    setLanguage(previous);
  });
});

describe('interface i18n fallback', () => {
  const translations = {
    zh_cn: { 'task.missing': '简体回退', 'task.own': '中文' },
    en_us: { 'task.missing': 'English fallback', 'task.enonly': 'English only' },
    neko: { 'task.own': '猫猫' },
    lzh: {},
  };

  it('falls back missing neko and lzh interface keys to zh_cn before en_us', () => {
    expect(lookupInterfaceI18n('$task.own', 'neko', translations)).toBe('猫猫');
    expect(lookupInterfaceI18n('$task.missing', 'neko', translations)).toBe('简体回退');
    expect(lookupInterfaceI18n('$task.missing', 'lzh', translations)).toBe('简体回退');
    expect(lookupInterfaceI18n('$task.enonly', 'lzh', translations)).toBe('English only');
  });
});

describe('language resolution and resource registry', () => {
  it('uses one normalization rule for interface keys and preferences', () => {
    expect(resolveLanguagePreference('zh')).toBe('zh-CN');
    expect(getInterfaceLangKey('zh')).toBe('zh_cn');
    expect(getInterfaceLangKey('neko')).toBe('neko');
    expect(getInterfaceLangKey('lzh')).toBe('lzh');
    expect(getInterfaceLangKey('system')).toBe(SUPPORTED_LANGUAGES[uiLanguage('system')].interfaceKey);
    expect(resolveLanguagePreference('fr-FR')).toBe('en-US');
  });

  it('registers every supported language resource exactly once', () => {
    const languages = getSupportedLanguages();
    expect(languages).toContain('neko');
    expect(languages).toContain('lzh');
    expect(Object.keys(SUPPORTED_LANGUAGES)).toEqual(languages);
    for (const language of languages) {
      expect(SUPPORTED_LANGUAGES[language].translation).toBeDefined();
      expect(i18n.hasResourceBundle(language, 'translation')).toBe(true);
    }
  });

  it('falls back missing neko/lzh keys to zh-CN before en-US', () => {
    i18n.addResource('zh-CN', 'translation', '__neko_fallback_zh__', '简体回退');
    i18n.addResource('en-US', 'translation', '__neko_fallback_en__', 'English fallback');
    expect(i18n.getFixedT('neko')('__neko_fallback_zh__')).toBe('简体回退');
    expect(i18n.getFixedT('lzh')('__neko_fallback_zh__')).toBe('简体回退');
    expect(i18n.getFixedT('neko')('__neko_fallback_en__')).toBe('English fallback');
    expect(i18n.getFixedT('lzh')('__neko_fallback_en__')).toBe('English fallback');
  });
});

describe('language preference storage', () => {
  it('persists and reads back explicit and system preferences', () => {
    const store = new Map<string, string>();
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
    } as unknown as Storage);
    setLanguage('vi-VN');
    expect(getStoredLanguagePreference()).toBe('vi-VN');
    setLanguage('neko');
    expect(getStoredLanguagePreference()).toBe('neko');
    setLanguage('lzh');
    expect(getStoredLanguagePreference()).toBe('lzh');
    setLanguage('system');
    expect(getStoredLanguagePreference()).toBe('system');
  });

  it('ignores preferences that are not supported languages', () => {
    const store = new Map<string, string>([['mxu-language', 'fr-FR']]);
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
    } as unknown as Storage);
    expect(getStoredLanguagePreference()).toBeNull();
  });

  it('keeps the switch working when restricted storage throws', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => {
        throw new Error('blocked');
      },
      setItem: () => {
        throw new Error('blocked');
      },
    });
    expect(getStoredLanguagePreference()).toBeNull();
    expect(() => setLanguage('ko-KR')).not.toThrow();
    expect(uiLanguage()).toBe('ko-KR');
  });
});
