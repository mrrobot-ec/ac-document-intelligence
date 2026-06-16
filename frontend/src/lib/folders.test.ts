import { describe, expect, it } from "vitest";
import {
  GROUP_LETTERS,
  HASH_GROUP,
  compareFolders,
  groupFolders,
  groupKeyForName,
  matchesFolder,
  normalizeFolderName,
  presentGroupKeys,
  sortFolders,
  type FolderLike,
} from "@/lib/folders";

const f = (folder_id: string, name: string): FolderLike => ({ folder_id, name });

describe("folders", () => {
  it("normalizeFolderName folds case and diacritics", () => {
    expect(normalizeFolderName("Abril")).toBe("abril");
    expect(normalizeFolderName("ÁÉÍÓÚ")).toBe("aeiou");
    expect(normalizeFolderName("Niñez")).toBe("ninez"); // Ñ folds to n
    expect(normalizeFolderName("  Fondos  ")).toBe("fondos"); // trimmed
    expect(normalizeFolderName("São Paulo")).toBe("sao paulo");
  });

  it("groupKeyForName maps the first letter, digits/symbols to #", () => {
    expect(groupKeyForName("Reports")).toBe("R");
    expect(groupKeyForName("ácido")).toBe("A"); // accented lead folds to A
    expect(groupKeyForName("Ñandú")).toBe("N");
    expect(groupKeyForName("4. Abril")).toBe(HASH_GROUP); // digit lead
    expect(groupKeyForName("3. Marzo")).toBe(HASH_GROUP);
    expect(groupKeyForName("_archive")).toBe(HASH_GROUP); // symbol lead
    expect(groupKeyForName("")).toBe(HASH_GROUP); // empty name
  });

  it("compareFolders is case-insensitive and numeric-aware", () => {
    expect(compareFolders(f("1", "abril"), f("2", "Abril"))).toBe(0); // case-insensitive
    // numeric: "Fund 2" sorts before "Fund 10" (not lexicographic)
    expect(compareFolders(f("1", "Fund 2"), f("2", "Fund 10"))).toBeLessThan(0);
  });

  it("sortFolders returns a sorted copy without mutating input", () => {
    const input = [f("1", "Marzo"), f("2", "abril"), f("3", "Brava")];
    const sorted = sortFolders(input);
    expect(sorted.map((x) => x.name)).toEqual(["abril", "Brava", "Marzo"]);
    expect(input.map((x) => x.name)).toEqual(["Marzo", "abril", "Brava"]); // untouched
  });

  it("matchesFolder is case- and diacritics-insensitive substring", () => {
    expect(matchesFolder(f("1", "Reportes Anuales"), "anual")).toBe(true);
    expect(matchesFolder(f("1", "Niñez"), "ninez")).toBe(true); // query plain, name accented
    expect(matchesFolder(f("1", "Niñez"), "ÑIÑ")).toBe(true); // query accented + upper
    expect(matchesFolder(f("1", "Abril"), "marzo")).toBe(false);
    expect(matchesFolder(f("1", "Anything"), "")).toBe(true); // empty query matches all
    expect(matchesFolder(f("1", "Anything"), "   ")).toBe(true); // whitespace-only matches all
  });

  it("groupFolders yields ordered, non-empty groups with # first then A–Z", () => {
    const groups = groupFolders([
      f("1", "Marzo"),
      f("2", "4. Abril"),
      f("3", "abril"),
      f("4", "3. Marzo"),
      f("5", "Brava"),
    ]);
    expect(groups.map((g) => g.key)).toEqual([HASH_GROUP, "A", "B", "M"]);
    // # group is internally sorted (numeric-aware): "3. Marzo" before "4. Abril"
    expect(groups[0].folders.map((x) => x.name)).toEqual(["3. Marzo", "4. Abril"]);
    expect(groups[1].folders.map((x) => x.name)).toEqual(["abril"]);
  });

  it("groupFolders omits empty letters", () => {
    const groups = groupFolders([f("1", "Zebra")]);
    expect(groups.map((g) => g.key)).toEqual(["Z"]);
  });

  it("presentGroupKeys reflects which rail letters have folders", () => {
    const present = presentGroupKeys([f("1", "Abril"), f("2", "9. Notas")]);
    expect(present.has("A")).toBe(true);
    expect(present.has(HASH_GROUP)).toBe(true);
    expect(present.has("B")).toBe(false);
  });

  it("GROUP_LETTERS is # then the 26 letters", () => {
    expect(GROUP_LETTERS).toHaveLength(27);
    expect(GROUP_LETTERS[0]).toBe(HASH_GROUP);
    expect(GROUP_LETTERS[1]).toBe("A");
    expect(GROUP_LETTERS[26]).toBe("Z");
  });
});
