import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import {
  Bug,
  ChefHat,
  ChevronDown,
  ChevronsUp,
  Clock,
  CookingPot,
  Fish,
  Flower2,
  Hand,
  MessageSquareMore,
  Music,
  Shell,
  SlidersHorizontal,
  Sparkles,
  Sprout,
  Store,
  Utensils,
  X,
  type LucideIcon,
} from 'lucide-react';
import {
  cropMarketWindowInfo,
  nextDailyResetCountdown,
  petitServerDayKey,
} from '@/stores/accountStateStore';
import { useAppStore } from '@/stores/appStore';
import {
  getExplorationStatusLabel,
  setExplorationEnabled,
  useExplorationStore,
} from '@/services/explorationService';
import { explorationFeatures, type ExplorationFeature } from '@/types/exploration';
import { isTauri } from '@/utils/paths';
import type { FlowerColorId, FlowerFamilyId } from '@/utils/flowerHybrid';
import { CookingWorkbenchModal } from './CookingWorkbenchModal';
import { CropWorkbenchModal, type CropWorkbenchTab } from './CropWorkbenchModal';
import { FlowerWorkbenchModal } from './FlowerWorkbenchModal';
import { SwitchTrack } from './ui/SwitchTrack';

export interface AccountStatusActionsProps {
  compact?: boolean;
}

interface AssistItemMeta {
  key: ExplorationFeature;
  icon: LucideIcon;
}

const ASSIST_ITEMS: readonly AssistItemMeta[] = [
  { key: 'AssistDialogue', icon: MessageSquareMore },
  { key: 'AssistPickup', icon: Hand },
  { key: 'AssistFishing', icon: Fish },
  { key: 'AssistAutoEat', icon: Utensils },
  { key: 'AssistAutoJump', icon: ChevronsUp },
  { key: 'AssistAutoCatch', icon: Shell },
  { key: 'AssistAutoBug', icon: Bug },
  { key: 'AssistRhythm', icon: Music },
  { key: 'AssistCooking', icon: CookingPot },
];

export function AccountStatusActions({ compact = false }: AccountStatusActionsProps) {
  const { t } = useTranslation();
  const rawDialogueHotkey = useAppStore((state) => state.hotkeys?.toggleDialogue || 'F9');
  const explorationSettings = useAppStore((state) => state.explorationSettings);
  const dialogueHotkey =
    rawDialogueHotkey === 'MouseX1'
      ? t('mouseKey.x1')
      : rawDialogueHotkey === 'MouseX2'
        ? t('mouseKey.x2')
        : rawDialogueHotkey === 'MouseMiddle'
          ? t('mouseKey.middle')
          : rawDialogueHotkey;
  const { enabled: assistEnabled, status: assistStatus, error: assistError } = useExplorationStore();
  const [now, setNow] = useState(() => Date.now());
  const [menuOpen, setMenuOpen] = useState(false);
  const [flowerOpen, setFlowerOpen] = useState(false);
  const [flowerJumpTarget, setFlowerJumpTarget] = useState<{
    family: FlowerFamilyId;
    color: FlowerColorId;
  } | null>(null);
  const [cropOpen, setCropOpen] = useState(false);
  const [cropInitialTab, setCropInitialTab] = useState<CropWorkbenchTab>('radiant');
  const [cookingOpen, setCookingOpen] = useState(false);

  const openCropWorkbench = (tab: CropWorkbenchTab = 'radiant') => {
    setCropInitialTab(tab);
    setCropOpen(true);
  };

  const handleJumpToFlower = (family: FlowerFamilyId, color: FlowerColorId) => {
    setCropOpen(false);
    setFlowerJumpTarget({ family, color });
    setFlowerOpen(true);
  };
  const [compactPopoverPos, setCompactPopoverPos] = useState<{ top: number; right: number } | null>(null);
  const configBtnRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  // 紧凑模式二级浮层点击外部或 Esc 关闭
  useEffect(() => {
    if (!compact || !menuOpen) return;
    const onMouseDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (
        popoverRef.current?.contains(target) ||
        configBtnRef.current?.contains(target)
      ) {
        return;
      }
      setMenuOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMenuOpen(false);
    };
    document.addEventListener('mousedown', onMouseDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onMouseDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [compact, menuOpen]);

  const dayKey = petitServerDayKey(now);
  const resetCountdown = nextDailyResetCountdown(now);
  const market = cropMarketWindowInfo(now);

  const enabledItems = useMemo(
    () => ASSIST_ITEMS.filter((item) => !!explorationSettings[item.key]),
    [explorationSettings],
  );
  const selectedCount = enabledItems.length;
  const totalCount = ASSIST_ITEMS.length;

  const openCompactMenu = () => {
    if (menuOpen) {
      setMenuOpen(false);
      return;
    }
    const rect = configBtnRef.current?.getBoundingClientRect();
    if (rect) {
      setCompactPopoverPos({
        top: rect.bottom + 6,
        right: Math.max(8, window.innerWidth - rect.right),
      });
    }
    setMenuOpen(true);
  };

  // 总开关：一键启停所有已勾选的常驻辅助项（保留子项配置）
  const handleToggleMaster = (next: boolean) => {
    if (!next) {
      setExplorationEnabled(false);
      return;
    }
    const store = useAppStore.getState();
    const hasAny = explorationFeatures.some(({ key }) => !!store.explorationSettings[key]);
    if (!hasAny) {
      // 未勾选任何项目时展开二级菜单引导勾选
      if (compact) {
        openCompactMenu();
      } else {
        setMenuOpen(true);
      }
      return;
    }
    setExplorationEnabled(true);
  };

  // 二级菜单子项开关：仅维护配置；若总开关已开，则实时生效，全部取消时自动关总开关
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

  const renderFeatureChecklist = () => (
    <div className="space-y-1">
      {ASSIST_ITEMS.map((item) => {
        const Icon = item.icon;
        const checked = !!explorationSettings[item.key];
        const isLive = assistEnabled && checked;
        const itemLabel = t(`residentAssist.features.${item.key}.label`);
        const itemHint = t(`residentAssist.features.${item.key}.hint`);
        return (
          <label
            key={item.key}
            title={itemHint}
            className={clsx(
              'relative flex cursor-pointer items-center justify-between gap-2 rounded-md border px-2 py-1.5 transition-colors',
              checked
                ? isLive && assistStatus === 'error'
                  ? 'border-warning/40 bg-warning/10'
                  : 'border-accent/35 bg-accent/8'
                : 'border-transparent bg-bg-primary/60 hover:bg-bg-hover/70',
            )}
          >
            <div className="min-w-0 flex items-center gap-2">
              <Icon
                className={clsx(
                  'h-3.5 w-3.5 shrink-0',
                  checked
                    ? isLive && assistStatus === 'error'
                      ? 'text-warning'
                      : 'text-accent'
                    : 'text-text-muted',
                )}
              />
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="text-[13px] font-medium text-text-primary">{itemLabel}</span>
                </div>
                <p className="truncate text-xs text-text-muted">{itemHint}</p>
              </div>
            </div>
            <input
              type="checkbox"
              role="switch"
              className="peer sr-only"
              checked={checked}
              onChange={(event) => handleToggleFeature(item.key, event.target.checked)}
            />
            <SwitchTrack checked={checked} />
          </label>
        );
      })}
    </div>
  );

  if (compact) {
    return (
      <div className="flex items-center gap-1.5 px-1">
        <span
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-bg-secondary px-2.5 py-1 text-xs text-text-secondary tabular-nums"
          title={t('quickAssist.resetTooltip', { dayKey, countdown: resetCountdown })}
        >
          <Clock className="h-3.5 w-3.5 text-accent" />
          {t('quickAssist.resetCompact', { countdown: resetCountdown })}
        </span>
        <button
          type="button"
          onClick={() => {
            setFlowerJumpTarget(null);
            setFlowerOpen(true);
          }}
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-bg-secondary px-2.5 py-1 text-xs font-medium text-text-primary transition-colors hover:border-accent/40 hover:bg-accent/10 hover:text-accent"
          title={t('quickAssist.flowerWorkbenchTooltip')}
        >
          <Flower2 className="h-3.5 w-3.5 text-accent" />
          {t('quickAssist.flowerWorkbenchShort')}
        </button>
        <button
          type="button"
          onClick={() => openCropWorkbench('radiant')}
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-bg-secondary px-2.5 py-1 text-xs font-medium text-text-primary transition-colors hover:border-accent/40 hover:bg-accent/10 hover:text-accent"
          title={t('quickAssist.cropWorkbenchTooltip')}
        >
          <Sprout className="h-3.5 w-3.5 text-accent" />
          {t('quickAssist.cropWorkbenchShort')}
        </button>
        <button
          type="button"
          onClick={() => setCookingOpen(true)}
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-bg-secondary px-2.5 py-1 text-xs font-medium text-text-primary transition-colors hover:border-accent/40 hover:bg-accent/10 hover:text-accent"
          title={t('quickAssist.cookingWorkbenchTooltip')}
        >
          <ChefHat className="h-3.5 w-3.5 text-accent" />
          {t('quickAssist.cookingWorkbenchShort')}
        </button>
        {isTauri() && (
          <>
            <button
              type="button"
              onClick={() => handleToggleMaster(!assistEnabled)}
              className={clsx(
                'inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition-colors',
                assistEnabled
                  ? assistStatus === 'error'
                    ? 'border-warning/50 bg-warning/15 text-warning hover:bg-warning/25'
                    : 'border-accent/50 bg-accent/15 text-accent hover:bg-accent/25'
                  : 'border-border bg-bg-secondary text-text-primary hover:bg-bg-hover',
              )}
              title={
                assistError ||
                (selectedCount > 0
                  ? t('residentAssist.compactTooltipSelected', {
                      status: getExplorationStatusLabel(assistStatus),
                      hotkey: dialogueHotkey,
                      items: enabledItems
                        .map((i) => t(`residentAssist.features.${i.key}.label`))
                        .join(t('residentAssist.itemSeparator')),
                    })
                  : t('residentAssist.compactTooltipEmpty', { hotkey: dialogueHotkey }))
              }
            >
              <Sparkles className="h-3.5 w-3.5" />
              {assistEnabled
                ? t('residentAssist.compactOn', { count: selectedCount })
                : selectedCount > 0
                  ? t('residentAssist.compactWithCount', { count: selectedCount })
                  : t('residentAssist.title')}
            </button>
            <button
              ref={configBtnRef}
              type="button"
              onClick={openCompactMenu}
              className={clsx(
                'inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium transition-colors',
                menuOpen
                  ? 'border-accent/50 bg-accent/15 text-accent'
                  : 'border-border bg-bg-secondary text-text-secondary hover:bg-bg-hover hover:text-text-primary',
              )}
              title={t('residentAssist.configTooltip')}
              aria-expanded={menuOpen}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
            </button>
            {menuOpen &&
              compactPopoverPos &&
              createPortal(
                <div
                  ref={popoverRef}
                  style={{ top: compactPopoverPos.top, right: compactPopoverPos.right }}
                  className="fixed z-[120] w-80 max-h-[calc(100vh-80px)] overflow-y-auto rounded-xl border border-border bg-bg-secondary p-3.5 shadow-lg space-y-2.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      <SlidersHorizontal className="h-4 w-4 text-accent" />
                      <span className="text-[13px] font-semibold text-text-primary">
                        {t('residentAssist.configTitle', {
                          selected: selectedCount,
                          total: totalCount,
                        })}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setMenuOpen(false)}
                      className="rounded p-1 text-text-muted hover:bg-bg-hover hover:text-text-primary"
                      aria-label={t('residentAssist.closeConfig')}
                    >
                      <X className="h-4 w-4" />
                    </button>
                  </div>
                  {renderFeatureChecklist()}
                  <p className="text-xs text-text-muted">{t('residentAssist.compactSaveHint')}</p>
                </div>,
                document.body,
              )}
          </>
        )}
        <FlowerWorkbenchModal
          open={flowerOpen}
          onClose={() => setFlowerOpen(false)}
          initialTarget={flowerJumpTarget}
        />
        <CropWorkbenchModal
          open={cropOpen}
          onClose={() => setCropOpen(false)}
          initialTab={cropInitialTab}
          onJumpToFlower={handleJumpToFlower}
        />
        <CookingWorkbenchModal open={cookingOpen} onClose={() => setCookingOpen(false)} />
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-border bg-bg-secondary p-3.5 space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-[13px] font-semibold text-text-primary">
              {t('quickAssist.title')}
            </span>
            <span className="rounded bg-accent/12 px-1.5 py-0.5 text-xs font-medium text-accent tabular-nums">
              {dayKey}
            </span>
          </div>
          <p className="mt-1 text-xs text-text-secondary tabular-nums">
            {t('quickAssist.resetCountdown', { countdown: resetCountdown })}
          </p>
        </div>
      </div>

      <button
        type="button"
        onClick={() => openCropWorkbench('market')}
        className="flex w-full flex-wrap items-center justify-between gap-x-2 gap-y-1 rounded-lg border border-border/60 bg-bg-primary/60 px-3 py-2 text-left text-xs transition-colors hover:border-accent/45 hover:bg-accent/10 group"
        title={t('quickAssist.cropMarketOpenTooltip')}
      >
        <span className="inline-flex items-center gap-1.5 text-text-secondary">
          <Store className="h-4 w-4 text-accent shrink-0" />
          <span className="text-[13px] font-semibold text-text-primary group-hover:text-accent transition-colors">
            {t('quickAssist.marketTitle')}
          </span>
          <span className="rounded bg-bg-tertiary px-1.5 py-0.5 text-xs font-medium text-text-primary">
            {market.label}
          </span>
        </span>
        <span className="text-xs text-text-secondary tabular-nums">
          {t('quickAssist.marketNextCountdown', {
            next: market.nextLabel,
            countdown: market.countdown,
          })}
        </span>
      </button>

      <button
        type="button"
        onClick={() => {
          setFlowerJumpTarget(null);
          setFlowerOpen(true);
        }}
        className="flex w-full items-center justify-between gap-2 rounded-lg border border-border/60 bg-bg-primary/60 px-3 py-2.5 text-left transition-colors hover:border-accent/45 hover:bg-accent/10 group"
        title={t('quickAssist.flowerWorkbenchTooltip')}
      >
        <span className="inline-flex items-center gap-2 min-w-0">
          <Flower2 className="h-4 w-4 shrink-0 text-accent" />
          <span className="truncate text-[13px] font-semibold text-text-primary group-hover:text-accent transition-colors">
            {t('quickAssist.flowerWorkbench')}
          </span>
        </span>
        <span className="shrink-0 text-xs text-text-secondary group-hover:text-accent transition-colors">
          {t('quickAssist.flowerWorkbenchMeta')}
        </span>
      </button>

      <button
        type="button"
        onClick={() => openCropWorkbench('radiant')}
        className="flex w-full items-center justify-between gap-2 rounded-lg border border-border/60 bg-bg-primary/60 px-3 py-2.5 text-left transition-colors hover:border-accent/45 hover:bg-accent/10 group"
        title={t('quickAssist.cropWorkbenchTooltip')}
      >
        <span className="inline-flex items-center gap-2 min-w-0">
          <Sprout className="h-4 w-4 shrink-0 text-accent" />
          <span className="truncate text-[13px] font-semibold text-text-primary group-hover:text-accent transition-colors">
            {t('quickAssist.cropWorkbench')}
          </span>
        </span>
        <span className="shrink-0 text-xs text-text-secondary group-hover:text-accent transition-colors">
          {t('quickAssist.cropWorkbenchMeta')}
        </span>
      </button>

      <button
        type="button"
        onClick={() => setCookingOpen(true)}
        className="flex w-full items-center justify-between gap-2 rounded-lg border border-border/60 bg-bg-primary/60 px-3 py-2.5 text-left transition-colors hover:border-accent/45 hover:bg-accent/10 group"
        title={t('quickAssist.cookingWorkbenchTooltip')}
      >
        <span className="inline-flex items-center gap-2 min-w-0">
          <ChefHat className="h-4 w-4 shrink-0 text-accent" />
          <span className="truncate text-[13px] font-semibold text-text-primary group-hover:text-accent transition-colors">
            {t('quickAssist.cookingWorkbench')}
          </span>
        </span>
        <span className="shrink-0 text-xs text-text-secondary group-hover:text-accent transition-colors">
          {t('quickAssist.cookingWorkbenchMeta')}
        </span>
      </button>

      {isTauri() && (
        <div
          className={clsx(
            'rounded-lg border transition-colors',
            assistEnabled
              ? assistStatus === 'error'
                ? 'border-warning/50 bg-warning/10'
                : 'border-accent/40 bg-accent/8'
              : 'border-border bg-bg-primary',
          )}
        >
          {/* 统一总开关行 */}
          <label
            className="relative flex cursor-pointer items-center justify-between gap-2 px-3 py-2.5"
            title={assistError || t('residentAssist.masterTooltip')}
          >
            <div className="min-w-0 flex items-center gap-2">
              <Sparkles
                className={clsx(
                  'h-4 w-4 shrink-0',
                  assistEnabled
                    ? assistStatus === 'error'
                      ? 'text-warning'
                      : 'text-accent'
                    : 'text-text-secondary',
                )}
              />
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[13px] font-semibold text-text-primary">
                    {t('residentAssist.title')}
                  </span>
                  <span className="rounded bg-bg-tertiary px-1.5 py-0.5 text-xs font-mono text-text-secondary">
                    {dialogueHotkey}
                  </span>
                  {assistEnabled && (
                    <span
                      className={clsx(
                        'rounded px-1.5 py-0.5 text-xs font-medium',
                        assistStatus === 'running'
                          ? 'bg-accent/15 text-accent'
                          : assistStatus === 'error'
                            ? 'bg-warning/15 text-warning'
                            : 'bg-bg-secondary text-text-muted',
                      )}
                    >
                      {getExplorationStatusLabel(assistStatus)}
                    </span>
                  )}
                </div>
                <p className="mt-0.5 truncate text-xs text-text-muted">
                  {assistError ||
                    (selectedCount > 0
                      ? t('residentAssist.selectedSummary', {
                          selected: selectedCount,
                          total: totalCount,
                        })
                      : t('residentAssist.noneSelectedHint'))}
                </p>
              </div>
            </div>
            <input
              type="checkbox"
              role="switch"
              className="peer sr-only"
              checked={assistEnabled}
              onChange={(event) => handleToggleMaster(event.target.checked)}
            />
            <SwitchTrack checked={assistEnabled} />
          </label>

          {/* 已选功能摘要 + 二级菜单展开栏 */}
          <button
            type="button"
            onClick={() => setMenuOpen((prev) => !prev)}
            className="flex w-full items-center justify-between gap-2 border-t border-border/60 px-3 py-2 text-left transition-colors hover:bg-bg-hover/50"
            aria-expanded={menuOpen}
          >
            <div className="flex min-w-0 flex-wrap items-center gap-1.5">
              {selectedCount > 0 ? (
                enabledItems.map((item) => (
                  <span
                    key={item.key}
                    className={clsx(
                      'inline-flex items-center rounded px-2 py-0.5 text-xs font-medium',
                      assistEnabled
                        ? 'bg-accent/15 text-accent'
                        : 'bg-bg-tertiary text-text-secondary',
                    )}
                  >
                    {t(`residentAssist.features.${item.key}.shortLabel`)}
                  </span>
                ))
              ) : (
                <span className="text-xs text-text-muted">
                  {t('residentAssist.clickToConfigure')}
                </span>
              )}
            </div>
            <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-text-secondary">
              <SlidersHorizontal className="h-3.5 w-3.5" />
              <span>{menuOpen ? t('residentAssist.collapse') : t('residentAssist.configure')}</span>
              <ChevronDown
                className={clsx('h-3.5 w-3.5 transition-transform', menuOpen && 'rotate-180')}
              />
            </span>
          </button>

          {/* 二级配置菜单（默认折叠，展开后勾选各项） */}
          {menuOpen && (
            <div className="border-t border-border/60 bg-bg-secondary/70 p-2.5 space-y-2 rounded-b-lg">
              {renderFeatureChecklist()}
              <p className="px-1 text-xs text-text-muted">
                {t('residentAssist.expandedSaveHint')}
              </p>
            </div>
          )}
        </div>
      )}

      <FlowerWorkbenchModal
        open={flowerOpen}
        onClose={() => setFlowerOpen(false)}
        initialTarget={flowerJumpTarget}
      />
      <CropWorkbenchModal
        open={cropOpen}
        onClose={() => setCropOpen(false)}
        initialTab={cropInitialTab}
        onJumpToFlower={handleJumpToFlower}
      />
      <CookingWorkbenchModal open={cookingOpen} onClose={() => setCookingOpen(false)} />
    </div>
  );
}
