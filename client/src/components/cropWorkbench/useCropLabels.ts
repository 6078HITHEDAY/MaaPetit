import { useTranslation } from 'react-i18next';
import { intlLocale } from '@/i18n';
import { localizedItemName } from '@/utils/handbook';
import { cropDetails } from '@/utils/handbookCrops';
import type { CropDef } from '@/utils/cropPlanting';

export function useCropLabels() {
  const { t, i18n } = useTranslation();
  const lang = intlLocale(i18n.language);
  const cropName = (crop: CropDef) => localizedItemName(crop.name, cropDetails[crop.seedId]?.enName, lang);
  const cycleTextFor = (crop: CropDef) => crop.singleDay
    ? t('cropWorkbench.singleDayCrop')
    : t('cropWorkbench.multiDayCrop', { rounds: crop.rounds });
  return { t, lang, cropName, cycleTextFor };
}
