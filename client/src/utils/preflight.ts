import { invoke } from '@tauri-apps/api/core';
import i18n from '@/i18n';
import { useAppStore } from '@/stores/appStore';
import type { Instance } from '@/types/interface';
import { isTauri } from '@/utils/paths';

export interface PreflightIssue {
  id: string;
  title: string;
  detail: string;
  /** Once confirmed, this reminder does not return. */
  once?: boolean;
}

const enabledTask = (instance: Instance, name: string) =>
  instance.selectedTasks.find((task) => task.taskName === name && task.enabled);

/**
 * Only the four movement keys must differ. Other actions share keys by default.
 */
function duplicateMoveKeys(): string[] {
  const state = useAppStore.getState();
  const definition = state.projectInterface?.option?.GameKeysMove;
  if (definition?.type !== 'input') return [];
  const saved = state.globalOptionValues?.GameKeysMove;
  const owners = new Map<string, string[]>();
  for (const input of definition.inputs) {
    const raw = (saved?.type === 'input' ? saved.values[input.name] : undefined) ?? input.default ?? '';
    const name = raw.trim().toLowerCase();
    if (name) owners.set(name, [...owners.get(name) ?? [], String(input.label ?? input.name)]);
  }
  return [...owners.entries()].filter(([, labels]) => labels.length > 1)
    .map(([key, labels]) => `${key.toUpperCase()}（${labels.join('、')}）`);
}

/** Checks everything knowable before touching the game; the rest stays with the task. */
export async function preflightIssues(instance: Instance): Promise<PreflightIssue[]> {
  const issues: PreflightIssue[] = [];
  const state = useAppStore.getState();

  const duplicates = duplicateMoveKeys();
  if (duplicates.length) {
    issues.push({
      id: 'duplicate-keys',
      title: i18n.t('preflight.duplicateMoveKeysTitle'),
      detail: i18n.t('preflight.duplicateMoveKeysDetail', { duplicates: duplicates.join('; ') }),
    });
  }

  const start = enabledTask(instance, '__MXU_PRETASK__start_game');
  const launcher = start?.optionValues.StartGameProgram;
  const path = launcher?.type === 'input' ? launcher.values.path?.trim() : '';
  if (path && isTauri()) {
    const exists = await invoke<boolean>('local_file_exists', { filename: path }).catch(() => true);
    if (!exists) {
      issues.push({
        id: 'launcher-missing',
        title: i18n.t('preflight.launcherMissingTitle'),
        detail: i18n.t('preflight.launcherMissingDetail', { path }),
      });
    }
  }

  return issues.filter((issue) => !issue.once || !state.preflightAcks.includes(issue.id));
}
