/**
 * Pure helpers for the Drive folder picker: normalize, sort, group A–Z, and
 * substring-match folder names. No React, no DOM — unit-tested in folders.test.ts.
 *
 * Diacritics policy: we fold accented letters to their base ASCII letter via
 * Unicode NFD decomposition + stripping combining marks (Á→A, É→E). This means
 * Spanish "Ñ" folds to "N" rather than getting its own section — a deliberate
 * simplification so the rail stays a clean A–Z (the owner has folders like
 * "Niñez" that should sit under N, not a separate Ñ). Digits/symbols bucket
 * under "#" (the owner has "4. Abril", "3. Marzo").
 */

export interface FolderLike {
  folder_id: string;
  name: string;
}

/** Bucket for non-alphabetic leads (digits, symbols, empty names). */
export const HASH_GROUP = "#";

/**
 * Canonical rail order: "#" first, then A–Z. The rail renders every entry and
 * dims the ones with no folders, so this list is the source of truth for which
 * buttons exist regardless of the current folder set.
 */
export const GROUP_LETTERS: readonly string[] = [
  HASH_GROUP,
  ..."ABCDEFGHIJKLMNOPQRSTUVWXYZ",
];

/**
 * Fold a name to a diacritics-free, lowercase form for case/accent-insensitive
 * comparison and search. Decompose (NFD) then drop combining marks so "Á"→"a".
 */
export function normalizeFolderName(name: string): string {
  return name
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "") // strip combining diacritical marks
    .toLowerCase()
    .trim();
}

/**
 * The group a folder sorts into: its first letter A–Z (diacritics folded), or
 * "#" when the first significant character is a digit/symbol or the name is
 * empty after normalization.
 */
export function groupKeyForName(name: string): string {
  const normalized = normalizeFolderName(name);
  const first = normalized.charAt(0);
  return first >= "a" && first <= "z" ? first.toUpperCase() : HASH_GROUP;
}

/** Locale-aware, case-insensitive, numeric-aware compare for folder names. */
export function compareFolders(a: FolderLike, b: FolderLike): number {
  return a.name.localeCompare(b.name, undefined, { sensitivity: "base", numeric: true });
}

/** A new array of folders sorted by {@link compareFolders} (does not mutate input). */
export function sortFolders<T extends FolderLike>(folders: readonly T[]): T[] {
  return [...folders].sort(compareFolders);
}

/** True when `query` (normalized) is a substring of the folder's normalized name. */
export function matchesFolder(folder: FolderLike, query: string): boolean {
  const q = normalizeFolderName(query);
  if (q === "") return true;
  return normalizeFolderName(folder.name).includes(q);
}

export interface FolderGroup<T extends FolderLike = FolderLike> {
  /** "#" or a single uppercase letter A–Z. */
  key: string;
  folders: T[];
}

/**
 * Sort folders then split into ordered groups ("#" first, then A–Z). Only
 * non-empty groups are returned; the rail uses {@link GROUP_LETTERS} to know
 * which letters to dim. Folders within each group are sorted.
 */
export function groupFolders<T extends FolderLike>(folders: readonly T[]): FolderGroup<T>[] {
  const sorted = sortFolders(folders);
  const byKey = new Map<string, T[]>();
  for (const folder of sorted) {
    const key = groupKeyForName(folder.name);
    const bucket = byKey.get(key);
    if (bucket) bucket.push(folder);
    else byKey.set(key, [folder]);
  }
  const groups: FolderGroup<T>[] = [];
  for (const key of GROUP_LETTERS) {
    const bucket = byKey.get(key);
    if (bucket && bucket.length > 0) groups.push({ key, folders: bucket });
  }
  return groups;
}

/** The set of group keys that contain at least one folder (for dimming the rail). */
export function presentGroupKeys(folders: readonly FolderLike[]): Set<string> {
  const present = new Set<string>();
  for (const folder of folders) present.add(groupKeyForName(folder.name));
  return present;
}
