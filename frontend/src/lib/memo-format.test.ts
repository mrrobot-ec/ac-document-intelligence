import { describe, expect, it } from "vitest";
import {
  claimKey,
  markerIndex,
  numberClaims,
  sortByStatusWorstFirst,
  statusLabel,
  statusRank,
  statusTone,
  type SectionLike,
} from "@/lib/memo-format";

interface Claim {
  claim_text: string;
  status: string;
}

const section = (...blocks: Claim[][]): SectionLike<Claim> => ({
  blocks: blocks.map((claims) => ({ claims })),
});

describe("memo-format", () => {
  describe("statusRank", () => {
    it("orders worst (mismatch) first and verified last", () => {
      expect(statusRank("mismatch")).toBeLessThan(statusRank("unverified"));
      expect(statusRank("unverified")).toBeLessThan(statusRank("opinion"));
      expect(statusRank("opinion")).toBeLessThan(statusRank("sourced"));
      expect(statusRank("sourced")).toBeLessThan(statusRank("verified"));
    });
    it("sorts unknown statuses after every known one", () => {
      expect(statusRank("wat")).toBeGreaterThan(statusRank("verified"));
    });
  });

  describe("sortByStatusWorstFirst", () => {
    it("puts mismatch/unverified above verified, stable within a status", () => {
      const rows = [
        { id: "a", status: "verified" },
        { id: "b", status: "mismatch" },
        { id: "c", status: "verified" },
        { id: "d", status: "unverified" },
        { id: "e", status: "sourced" },
      ];
      const sorted = sortByStatusWorstFirst(rows, (r) => r.status);
      expect(sorted.map((r) => r.id)).toEqual(["b", "d", "e", "a", "c"]);
    });
    it("does not mutate the input", () => {
      const rows = [{ status: "verified" }, { status: "mismatch" }];
      const copy = [...rows];
      sortByStatusWorstFirst(rows, (r) => r.status);
      expect(rows).toEqual(copy);
    });
  });

  describe("statusTone", () => {
    it("maps each known status to its tone", () => {
      expect(statusTone("verified")).toBe("good");
      expect(statusTone("sourced")).toBe("sourced");
      expect(statusTone("opinion")).toBe("neutral");
      expect(statusTone("mismatch")).toBe("loud");
      expect(statusTone("unverified")).toBe("loud");
    });
    it("fails closed on unknown statuses (loud)", () => {
      expect(statusTone("???")).toBe("loud");
    });
  });

  describe("numberClaims", () => {
    it("numbers claims 1..n across sections/blocks in reading order", () => {
      const sections = [
        section([{ claim_text: "a", status: "verified" }], [{ claim_text: "b", status: "mismatch" }]),
        section([
          { claim_text: "c", status: "sourced" },
          { claim_text: "d", status: "opinion" },
        ]),
      ];
      const numbered = numberClaims(sections);
      expect(numbered.map((n) => n.marker)).toEqual([1, 2, 3, 4]);
      expect(numbered.map((n) => n.claim.claim_text)).toEqual(["a", "b", "c", "d"]);
      // coordinates are correct for the join key
      expect(numbered[3]).toMatchObject({ sectionIndex: 1, blockIndex: 0, claimIndex: 1 });
    });
    it("tolerates sections/blocks with no claims", () => {
      const sections: SectionLike<Claim>[] = [
        { blocks: [{ claims: [] }, { claims: null }] },
        { blocks: null },
        section([{ claim_text: "only", status: "verified" }]),
      ];
      const numbered = numberClaims(sections);
      expect(numbered).toHaveLength(1);
      expect(numbered[0].marker).toBe(1);
    });
  });

  describe("markerIndex / claimKey", () => {
    it("resolves a claim coordinate back to its marker", () => {
      const sections = [
        section([{ claim_text: "a", status: "verified" }]),
        section([
          { claim_text: "b", status: "mismatch" },
          { claim_text: "c", status: "verified" },
        ]),
      ];
      const idx = markerIndex(numberClaims(sections));
      expect(idx.get(claimKey(0, 0, 0))).toBe(1);
      expect(idx.get(claimKey(1, 0, 0))).toBe(2);
      expect(idx.get(claimKey(1, 0, 1))).toBe(3);
      expect(idx.get(claimKey(9, 9, 9))).toBeUndefined();
    });
  });

  describe("statusLabel", () => {
    it("title-cases known and unknown statuses", () => {
      expect(statusLabel("verified")).toBe("Verified");
      expect(statusLabel("mismatch")).toBe("Mismatch");
      expect(statusLabel("weird")).toBe("Weird");
    });
  });
});
