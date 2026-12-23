import { EXTRA_COOKING_LOCALES, resolveExtraCookingLocale } from './cuisineRecipesLocales';
import { VI_MATERIAL_FALLBACK_NAMES } from './cuisineRecipesVi';
import { isVietnameseLanguage, localizedItemName, localizedPackName } from './handbook';
import { isChineseDerivedLanguage, isClassicalChineseLanguage } from '@/i18n';
import { cookingItems } from './handbookCooking';

export function cookingMaterialName(id: string | number, name: string, language: string) {
  if (isClassicalChineseLanguage(language)) {
    return localizedPackName(name, language)
      ?? EXTRA_COOKING_LOCALES['zh-TW'].materialFallbacks[name]
      ?? localizedItemName(name, cookingItems[String(id)]?.enName, language);
  }
  if (isChineseDerivedLanguage(language)) {
    return localizedItemName(name, cookingItems[String(id)]?.enName, language);
  }
  const extra = resolveExtraCookingLocale(language);
  const translation = isVietnameseLanguage(language)
    ? VI_MATERIAL_FALLBACK_NAMES[name]
    : extra && EXTRA_COOKING_LOCALES[extra].materialFallbacks[name];
  return localizedItemName(name, translation || cookingItems[String(id)]?.enName, language);
}
