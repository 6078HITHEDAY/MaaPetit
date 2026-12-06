import { useEffect, useMemo } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import {
  BookOpen,
  Bug,
  ChevronsUp,
  Compass,
  CookingPot,
  Fish,
  Footprints,
  Gift,
  Hand,
  MessageSquareMore,
  Music,
  RotateCcw,
  Shell,
  Sparkles,
  Utensils,
  X,
  type LucideIcon,
} from 'lucide-react';
import { useAppStore } from '@/stores/appStore';
import {
  getExplorationStatusLabel,
  setExplorationEnabled,
  useExplorationStore,
} from '@/services/explorationService';
import {
  explorationFeatures,
  type ExplorationCategory,
  type ExplorationFeature,
} from '@/types/exploration';
import { SwitchTrack } from './ui/SwitchTrack';

export interface AssistItemMeta {
  key: ExplorationFeature;
  category: ExplorationCategory;
  icon: LucideIcon;
}

export const ASSIST_ITEMS: readonly AssistItemMeta[] = [
  { key: 'AssistDialogue', category: 'explore', icon: MessageSquareMore },
  { key: 'AssistPickup', category: 'explore', icon: Hand },
  { key: 'AssistAutoJump', category: 'explore', icon: ChevronsUp },
  { key: 'AssistAutoEat', category: 'explore', icon: Utensils },
  { key: 'AssistFishing', category: 'activity', icon: Fish },
  { key: 'AssistAutoCatch', category: 'activity', icon: Shell },
  { key: 'AssistAutoBug', category: 'activity', icon: Bug },
  { key: 'AssistRhythm', category: 'activity', icon: Music },
  { key: 'AssistCooking', category: 'activity', icon: CookingPot },
  { key: 'AssistFootprints', category: 'claim', icon: Footprints },
  { key: 'AssistEncyclopedia', category: 'claim', icon: BookOpen },
];

interface CategoryMeta {
  id: ExplorationCategory;
  icon: LucideIcon;
}

const CATEGORIES: readonly CategoryMeta[] = [
  { id: 'explore', icon: Compass },
  { id: 'activity', icon: Fish },
  { id: 'claim', icon: Gift },
];

export interface ResidentAssistModalProps {
  open: boolean;
  onClose: () => void;
  hotkeyLabel: string;
}

export function ResidentAssistModal({
  open,
  onClose,
  hotkeyLabel,
}: ResidentAssistModalProps) {
  const { t } = useTranslation();
  const explorationSettings = useAppStore((state) => state.explorationSettings);
  const { enabled: assistEnabled, status: assistStatus, error: assistError } =
    useExplorationStore();

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  const selectedCount = useMemo(
    () => ASSIST_ITEMS.filter((item) => !!explorationSettings[item.key]).length,
    [explorationSettings],
  );
  const totalCount = ASSIST_ITEMS.length;

  if (!open) return null;

  const handleToggleFeature = (feature: ExplorationFeature, next: boolean) => {
    const store = useAppStore.getState();
    store.setExplorationFeature(feature, next);
    if (!next && useExplorationStore.getState().enabled) {
      const stillAny = explorationFeatures.some(
        ({ key }) => key !== feature && !!store.explorationSettings[key],
      );
      if (!stillAny) {
        setExplorationEnabled(false);
      }
    }
  };

  const handleToggleMaster = (next: boolean) => {
    if (!next) {
      setExplorationEnabled(false);
      return;
    }
    const store = useAppStore.getState();
    const hasAny = explorationFeatures.some(({ key }) => !!store.explorationSettings[key]);
    if (!hasAny) return;
    setExplorationEnabled(true);
  };

  const handleToggleCategory = (category: ExplorationCategory, enableAll: boolean) => {
    const store = useAppStore.getState();
    const items = ASSIST_ITEMS.filter((item) => item.category === category);
    for (const item of items) {
      store.setExplorationFeature(item.key, enableAll);
    }
    if (!enableAll && useExplorationStore.getState().enabled) {
      const updated = useAppStore.getState().explorationSettings;
      const stillAny = explorationFeatures.some(({ key }) => !!updated[key]);
      if (!stillAny) {
        setExplorationEnabled(false);
      }
    }
  };

  const handleDisableAll = () => {
    const store = useAppStore.getState();
    for (const item of ASSIST_ITEMS) {
      store.setExplorationFeature(item.key, false);
    }
    if (useExplorationStore.getState().enabled) {
      setExplorationEnabled(false);
    }
  };

  const handleResetDefaults = () => {
    const store = useAppStore.getState();
    for (const feature of explorationFeatures) {
      store.setExplorationFeature(feature.key, feature.defaultValue);
    }
  };

  return createPortal(
    <div
      className="fixed inset-0 z-[130] flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t('residentAssist.modalTitle')}
        className="flex max-h-[86vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-border bg-bg-secondary shadow-2xl"
      >
        {/* 顶栏：标题、总开关与状态 */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-bg-primary/60 px-5 py-3.5">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-accent/15 text-accent">
              <Sparkles className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-base font-semibold text-text-primary">
                  {t('residentAssist.modalTitle')}
                </h2>
                <span className="rounded bg-bg-tertiary px-1.5 py-0.5 font-mono text-xs text-text-secondary">
                  {hotkeyLabel}
                </span>
                <span
                  className={clsx(
                    'rounded px-2 py-0.5 text-xs font-medium',
                    assistEnabled
                      ? assistStatus === 'running'
                        ? 'bg-accent/15 text-accent'
                        : assistStatus === 'error'
                          ? 'bg-warning/15 text-warning'
                          : 'bg-bg-tertiary text-text-secondary'
                      : 'bg-bg-tertiary text-text-muted',
                  )}
                >
                  {getExplorationStatusLabel(assistStatus)}
                </span>
              </div>
              <p className="mt-0.5 text-xs text-text-muted">
                {t('residentAssist.modalSubtitle', {
                  selected: selectedCount,
                  total: totalCount,
                })}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <label
              className={clsx(
                'relative flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors',
                assistEnabled
                  ? 'border-accent/40 bg-accent/12 text-accent'
                  : 'border-border bg-bg-secondary text-text-primary hover:bg-bg-hover',
                selectedCount === 0 && !assistEnabled && 'opacity-50 cursor-not-allowed',
              )}
              title={t('residentAssist.masterTooltip')}
            >
              <span>{t('residentAssist.masterSwitchLabel')}</span>
              <input
                type="checkbox"
                role="switch"
                className="peer sr-only"
                disabled={selectedCount === 0 && !assistEnabled}
                checked={assistEnabled}
                onChange={(event) => handleToggleMaster(event.target.checked)}
              />
              <SwitchTrack checked={assistEnabled} />
            </label>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-text-muted transition-colors hover:bg-bg-hover hover:text-text-primary"
              aria-label={t('residentAssist.closeConfig')}
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* 错误提示栏 */}
        {assistError && (
          <div className="border-b border-warning/30 bg-warning/10 px-5 py-2 text-xs text-warning">
            {assistError}
          </div>
        )}

        {/* 主体：按场景分组管理开关 */}
        <div className="flex-1 space-y-5 overflow-y-auto p-5">
          {CATEGORIES.map((category) => {
            const GroupIcon = category.icon;
            const items = ASSIST_ITEMS.filter((item) => item.category === category.id);
            const groupSelected = items.filter((item) => !!explorationSettings[item.key]).length;
            const allOn = groupSelected === items.length;
            return (
              <section key={category.id} className="space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <GroupIcon className="h-4 w-4 shrink-0 text-accent" />
                    <h3 className="text-[13px] font-semibold text-text-primary">
                      {t(`residentAssist.groups.${category.id}.title`)}
                    </h3>
                    <span className="rounded bg-bg-tertiary px-1.5 py-0.5 text-[11px] font-medium text-text-secondary tabular-nums">
                      {groupSelected}/{items.length}
                    </span>
                    <span className="hidden text-xs text-text-muted sm:inline">
                      · {t(`residentAssist.groups.${category.id}.desc`)}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleToggleCategory(category.id, !allOn)}
                    className="rounded-md border border-border bg-bg-primary/70 px-2.5 py-1 text-xs font-medium text-text-secondary transition-colors hover:border-accent/40 hover:text-accent"
                  >
                    {allOn
                      ? t('residentAssist.disableGroup')
                      : t('residentAssist.enableGroup')}
                  </button>
                </div>

                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  {items.map((item) => {
                    const Icon = item.icon;
                    const checked = !!explorationSettings[item.key];
                    const isLive = assistEnabled && checked;
                    const itemLabel = t(`residentAssist.features.${item.key}.label`);
                    const itemHint = t(`residentAssist.features.${item.key}.hint`);
                    return (
                      <label
                        key={item.key}
                        className={clsx(
                          'relative flex cursor-pointer items-start justify-between gap-3 rounded-xl border p-3 transition-colors',
                          checked
                            ? isLive && assistStatus === 'error'
                              ? 'border-warning/45 bg-warning/10'
                              : 'border-accent/40 bg-accent/8'
                            : 'border-border/70 bg-bg-primary/60 hover:border-border hover:bg-bg-hover/55',
                        )}
                      >
                        <div className="flex min-w-0 items-start gap-2.5">
                          <div
                            className={clsx(
                              'mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg',
                              checked
                                ? isLive && assistStatus === 'error'
                                  ? 'bg-warning/15 text-warning'
                                  : 'bg-accent/15 text-accent'
                                : 'bg-bg-tertiary text-text-muted',
                            )}
                          >
                            <Icon className="h-4 w-4" />
                          </div>
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span className="text-[13px] font-semibold text-text-primary">
                                {itemLabel}
                              </span>
                            </div>
                            <p className="mt-1 text-xs leading-relaxed text-text-muted">
                              {itemHint}
                            </p>
                          </div>
                        </div>
                        <div className="pt-0.5 shrink-0">
                          <input
                            type="checkbox"
                            role="switch"
                            className="peer sr-only"
                            checked={checked}
                            onChange={(event) =>
                              handleToggleFeature(item.key, event.target.checked)
                            }
                          />
                          <SwitchTrack checked={checked} />
                        </div>
                      </label>
                    );
                  })}
                </div>
              </section>
            );
          })}
        </div>

        {/* 底栏：快捷操作与性能说明 */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-bg-primary/60 px-5 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleResetDefaults}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-bg-secondary px-3 py-1.5 text-xs font-medium text-text-secondary transition-colors hover:border-accent/40 hover:text-text-primary"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              {t('residentAssist.resetDefaults')}
            </button>
            <button
              type="button"
              onClick={handleDisableAll}
              disabled={selectedCount === 0}
              className="rounded-lg border border-border bg-bg-secondary px-3 py-1.5 text-xs font-medium text-text-secondary transition-colors hover:border-warning/40 hover:text-warning disabled:opacity-45"
            >
              {t('residentAssist.disableAll')}
            </button>
          </div>
          <div className="flex items-center gap-3">
            <span className="hidden text-xs text-text-muted md:inline">
              {t('residentAssist.expandedSaveHint')}
            </span>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg bg-accent px-4 py-1.5 text-xs font-medium text-white transition-opacity hover:opacity-90"
            >
              {t('residentAssist.done')}
            </button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}
