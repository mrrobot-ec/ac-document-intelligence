/**
 * Pure helpers for the memo / audit screens. No React, no I/O — unit-testable in
 * isolation (see memo-format.test.ts). Two jobs:
 *   1. number claim markers sequentially across a memo's sections/blocks/claims so
 *      the superscript chips read 1, 2, 3 … in reading order;
 *   2. order claim statuses "worst first" so the all-claims audit table defaults to
 *      surfacing the things a reviewer must look at (mismatch/unverified) above the
 *      benign verified/sourced/opinion rows.
 */

/** The five claim statuses the verifier emits. `unknown` covers any value we don't recognise. */
export type ClaimStatus =
  | "verified"
  | "mismatch"
  | "unverified"
  | "sourced"
  | "opinion";

/** Visual tone buckets — drives the chip colour (aston/gold/grey/clay). */
export type ClaimTone = "good" | "sourced" | "neutral" | "loud";

/**
 * Worst-first ordering for the audit table. Lower rank = more urgent. `mismatch`
 * and `unverified` are the ones a human must act on, so they sort to the top;
 * `verified` is the most benign. Unknown statuses sort last.
 */
const STATUS_RANK: Record<string, number> = {
  mismatch: 0,
  unverified: 1,
  opinion: 2,
  sourced: 3,
  verified: 4,
};

/** Rank for a status (worst-first). Unknown statuses fall after every known one. */
export function statusRank(status: string): number {
  return STATUS_RANK[status] ?? 99;
}

/**
 * Sort a list worst-first by claim status (stable: equal-status items keep their
 * incoming order, so within a status they stay in reading order). Returns a new array.
 */
export function sortByStatusWorstFirst<T>(
  items: readonly T[],
  statusOf: (item: T) => string,
): T[] {
  return items
    .map((item, i) => ({ item, i }))
    .sort((a, b) => {
      const d = statusRank(statusOf(a.item)) - statusRank(statusOf(b.item));
      return d !== 0 ? d : a.i - b.i;
    })
    .map((x) => x.item);
}

/** Map a raw status string to a display tone. Unknown → loud (fail-closed: surface it). */
export function statusTone(status: string): ClaimTone {
  switch (status) {
    case "verified":
      return "good";
    case "sourced":
      return "sourced";
    case "opinion":
      return "neutral";
    case "mismatch":
    case "unverified":
      return "loud";
    default:
      return "loud";
  }
}

/** A claim with a stable 1-based marker number, ready to render as a superscript chip. */
export interface NumberedClaim<C> {
  claim: C;
  /** 1-based index across the whole memo, in section→block→claim reading order. */
  marker: number;
  sectionIndex: number;
  blockIndex: number;
  claimIndex: number;
}

/** Minimal structural shapes the numbering walks — keeps the helper decoupled from the API types. */
export interface BlockLike<C> {
  claims?: readonly C[] | null;
}
export interface SectionLike<C> {
  blocks?: readonly BlockLike<C>[] | null;
}

/**
 * Walk a memo's sections → blocks → claims in reading order and assign each claim a
 * stable 1-based marker. The marker is what the inline superscript chip shows and is
 * the key the all-claims table joins on, so it MUST match between the two views — this
 * is the single source of truth for that numbering.
 */
export function numberClaims<C>(sections: readonly SectionLike<C>[]): NumberedClaim<C>[] {
  const out: NumberedClaim<C>[] = [];
  let marker = 0;
  sections.forEach((section, sectionIndex) => {
    (section.blocks ?? []).forEach((block, blockIndex) => {
      (block.claims ?? []).forEach((claim, claimIndex) => {
        marker += 1;
        out.push({ claim, marker, sectionIndex, blockIndex, claimIndex });
      });
    });
  });
  return out;
}

/**
 * Build a lookup from a claim's (section, block, claim) coordinate to its marker, so
 * the inline renderer can resolve a marker without re-walking the tree per block. Key
 * format: `"<s>:<b>:<c>"`.
 */
export function markerIndex<C>(numbered: readonly NumberedClaim<C>[]): Map<string, number> {
  const m = new Map<string, number>();
  for (const n of numbered) {
    m.set(`${n.sectionIndex}:${n.blockIndex}:${n.claimIndex}`, n.marker);
  }
  return m;
}

/** Coordinate key for {@link markerIndex} — kept here so callers can't drift the format. */
export function claimKey(sectionIndex: number, blockIndex: number, claimIndex: number): string {
  return `${sectionIndex}:${blockIndex}:${claimIndex}`;
}

/** Human label for a status (Title Case), tolerant of unknown values. */
export function statusLabel(status: string): string {
  const known: Record<string, string> = {
    verified: "Verified",
    mismatch: "Mismatch",
    unverified: "Unverified",
    sourced: "Sourced",
    opinion: "Opinion",
  };
  return known[status] ?? status.charAt(0).toUpperCase() + status.slice(1);
}
