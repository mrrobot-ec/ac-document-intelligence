import { describe, expect, it } from "vitest";
import {
  collidingMonths,
  datasetDisplayName,
  fmtCreated,
  fmtFees,
  fmtLiquidity,
  groupMappingRows,
  rowCollides,
} from "@/lib/universe-format";

const issue = (severity: string, rule: string, detail: string) => ({ severity, rule, detail });
const mrow = (canonical: string, month?: string | null) => ({ canonical, month });

describe("universe-format", () => {
  describe("fmtFees", () => {
    it("renders mgmt / perf compactly", () => {
      expect(fmtFees({ management_fee_pct: 1.5, incentive_fee_pct: 20 })).toBe("1.5 / 20");
    });
    it("fills missing sides with a dash", () => {
      expect(fmtFees({ management_fee_pct: 2 })).toBe("2 / —");
      expect(fmtFees({ incentive_fee_pct: 15 })).toBe("— / 15");
    });
    it("returns a dash when neither side is present or numeric", () => {
      expect(fmtFees({})).toBe("—");
      expect(fmtFees({ management_fee_pct: "1.5", incentive_fee_pct: null })).toBe("—");
    });
  });

  describe("fmtLiquidity", () => {
    it("leads with frequency and inline notice days", () => {
      expect(fmtLiquidity({ redemption_frequency: "quarterly", notice_days: 90 })).toBe("Quarterly +90d");
    });
    it("appends gate and lockup clauses only when > 0", () => {
      expect(
        fmtLiquidity({
          redemption_frequency: "quarterly",
          notice_days: 90,
          gate_pct: 25,
          lockup_months: 12,
        }),
      ).toBe("Quarterly +90d · 25% gate · 12m lock");
      // zero gate / lockup are dropped
      expect(
        fmtLiquidity({ redemption_frequency: "monthly", notice_days: 30, gate_pct: 0, lockup_months: 0 }),
      ).toBe("Monthly +30d");
    });
    it("handles a notice with no frequency", () => {
      expect(fmtLiquidity({ notice_days: 45 })).toBe("+45d notice");
    });
    it("returns a dash when nothing is known", () => {
      expect(fmtLiquidity({})).toBe("—");
      expect(fmtLiquidity({ redemption_frequency: "", notice_days: "soon" })).toBe("—");
    });
  });

  describe("datasetDisplayName", () => {
    it("strips a trailing data-file extension", () => {
      expect(datasetDisplayName("design-audit-universe.csv")).toBe("design-audit-universe");
      expect(datasetDisplayName("book.XLSX")).toBe("book");
    });
    it("leaves dotted display names and unknown extensions intact", () => {
      expect(datasetDisplayName("Demo universe v1.2")).toBe("Demo universe v1.2");
      expect(datasetDisplayName("Demo universe — cleaned")).toBe("Demo universe — cleaned");
    });
    it("falls back to a dash on empty input", () => {
      expect(datasetDisplayName("")).toBe("—");
      expect(datasetDisplayName("   ")).toBe("—");
    });
  });

  describe("fmtCreated", () => {
    it("formats an ISO date and dashes a bad one", () => {
      expect(fmtCreated("2026-06-11T20:27:34.955914+00:00")).toMatch(/2026/);
      expect(fmtCreated("not-a-date")).toBe("—");
    });
  });

  describe("collidingMonths", () => {
    it("parses the month from duplicate_month blockers only", () => {
      const got = collidingMonths([
        issue("blocker", "duplicate_month", "Pinnacle CTA Fund: duplicated month 2024-06"),
        issue("warning", "missing_month", "Drummond Long Fund: no return for 2024-05"),
        issue("blocker", "other_rule", "something 2025-01"),
      ]);
      expect([...got]).toEqual(["2024-06"]);
    });
    it("returns an empty set when there are no duplicate-month blockers", () => {
      expect(collidingMonths([]).size).toBe(0);
    });
  });

  describe("rowCollides", () => {
    const set = new Set(["2024-06"]);
    it("flags only return-month rows whose month is in the set", () => {
      expect(rowCollides(mrow("return_month", "2024-06"), set)).toBe(true);
      expect(rowCollides(mrow("return_month", "2024-07"), set)).toBe(false);
      expect(rowCollides(mrow("aum_musd", null), set)).toBe(false);
    });
  });

  describe("groupMappingRows", () => {
    it("collapses a contiguous run of >=2 month columns into one summary row", () => {
      const grouped = groupMappingRows([
        mrow("fund_name", null),
        mrow("return_month", "2024-01"),
        mrow("return_month", "2024-02"),
        mrow("return_month", "2024-03"),
        mrow("ignore", null),
      ]);
      expect(grouped.map((g) => g.kind)).toEqual(["single", "month-run", "single"]);
      const run = grouped[1];
      if (run.kind !== "month-run") throw new Error("expected a month-run");
      expect(run.count).toBe(3);
      expect(run.from).toBe("2024-01");
      expect(run.to).toBe("2024-03");
      expect(run.firstIndex).toBe(1);
    });
    it("keeps a lone month column as a single row", () => {
      const grouped = groupMappingRows([mrow("fund_name", null), mrow("return_month", "2024-06")]);
      expect(grouped.map((g) => g.kind)).toEqual(["single", "single"]);
    });
  });
});
