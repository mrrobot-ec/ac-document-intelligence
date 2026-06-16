import { describe, expect, it } from "vitest";
import {
  benchmarkBadge,
  buildHeatmap,
  compareRows,
  fmtMetric,
  heatColor,
  isPercentMetric,
  isSignedMetric,
  maxAbs,
  metricLabel,
  parseAppendix,
  parseAppendixFund,
  rfNote,
  sortRows,
  type SortableRow,
} from "@/lib/dashboard-format";

// The backend emits RAW snake_case metric keys (COLUMNS in
// app/features/metrics/service.py). Both the label map and the percent set are
// keyed on those raw keys.
const RAW_COLUMNS = [
  "cumulative_return", "annualized_return", "annualized_vol", "sharpe", "sortino",
  "max_drawdown", "calmar", "pct_positive_months", "lag1_autocorr", "smoothing_adj_sharpe",
  "correlation", "beta", "alpha_ann", "tracking_error", "information_ratio",
];

describe("metricLabel", () => {
  it("maps every raw backend key to a short display label", () => {
    expect(metricLabel("cumulative_return")).toBe("Cum");
    expect(metricLabel("annualized_return")).toBe("CAGR");
    expect(metricLabel("annualized_vol")).toBe("Vol");
    expect(metricLabel("sharpe")).toBe("Sharpe");
    expect(metricLabel("max_drawdown")).toBe("MaxDD");
    expect(metricLabel("pct_positive_months")).toBe("%Pos");
    expect(metricLabel("smoothing_adj_sharpe")).toBe("Sm.Sharpe");
    expect(metricLabel("alpha_ann")).toBe("Alpha");
    expect(metricLabel("tracking_error")).toBe("TE");
    expect(metricLabel("information_ratio")).toBe("IR");
  });
  it("covers every column the backend emits (no raw snake_case leaks to the UI)", () => {
    for (const key of RAW_COLUMNS) {
      const label = metricLabel(key);
      expect(label).not.toBe(key); // a real label, never the raw key
      expect(label).not.toContain("_"); // never snake_case
    }
  });
  it("falls back to the raw key for an unknown metric", () => {
    expect(metricLabel("mystery_metric")).toBe("mystery_metric");
  });
});

describe("fmtMetric", () => {
  it("signs directional percent metrics (+/-) but renders magnitude metrics unsigned (allocator convention; keyed on raw keys)", () => {
    // Directional: returns / CAGR / alpha carry an explicit sign.
    expect(fmtMetric("annualized_return", 0.1234)).toBe("+12.34%");
    expect(fmtMetric("cumulative_return", 1.5)).toBe("+150.00%");
    expect(fmtMetric("alpha_ann", 0.0774)).toBe("+7.74%");
    expect(fmtMetric("alpha_ann", -0.012)).toBe("-1.20%");
    // Magnitude: vol / %positive / tracking error are non-negative — no leading "+".
    expect(fmtMetric("annualized_vol", 0.082)).toBe("8.20%");
    expect(fmtMetric("pct_positive_months", 0.625)).toBe("62.50%");
    expect(fmtMetric("tracking_error", 0.034)).toBe("3.40%");
    // Drawdown is ≤ 0 and shows only its own intrinsic "-" (no "+0.00%" at zero).
    expect(fmtMetric("max_drawdown", -0.0401)).toBe("-4.01%");
    expect(fmtMetric("max_drawdown", 0)).toBe("0.00%");
  });
  it("knows which metrics are directional (signed) vs magnitude (unsigned)", () => {
    expect(isSignedMetric("annualized_return")).toBe(true);
    expect(isSignedMetric("cumulative_return")).toBe(true);
    expect(isSignedMetric("alpha_ann")).toBe(true);
    expect(isSignedMetric("annualized_vol")).toBe(false);
    expect(isSignedMetric("pct_positive_months")).toBe(false);
    expect(isSignedMetric("tracking_error")).toBe(false);
    expect(isSignedMetric("max_drawdown")).toBe(false);
  });
  it("renders ratio metrics to 2dp (keyed on raw keys)", () => {
    expect(fmtMetric("sharpe", 1.423)).toBe("1.42");
    expect(fmtMetric("beta", -0.3)).toBe("-0.30");
    expect(fmtMetric("information_ratio", 0)).toBe("0.00");
    expect(fmtMetric("sortino", 2.1)).toBe("2.10");
    expect(fmtMetric("calmar", 0.85)).toBe("0.85");
    expect(fmtMetric("correlation", 0.55)).toBe("0.55");
    expect(fmtMetric("lag1_autocorr", 0.42)).toBe("0.42");
    expect(fmtMetric("smoothing_adj_sharpe", 0.9)).toBe("0.90");
  });
  it("renders null/NaN as an em dash", () => {
    expect(fmtMetric("sharpe", null)).toBe("—");
    expect(fmtMetric("annualized_return", undefined)).toBe("—");
    expect(fmtMetric("annualized_vol", NaN)).toBe("—");
  });
  it("knows which columns are percent-shaped", () => {
    expect(isPercentMetric("annualized_vol")).toBe(true);
    expect(isPercentMetric("annualized_return")).toBe(true);
    expect(isPercentMetric("sharpe")).toBe(false);
    expect(isPercentMetric("beta")).toBe(false);
    expect(isPercentMetric("lag1_autocorr")).toBe(false);
  });
});

describe("parseAppendixFund / parseAppendix", () => {
  // Verbatim shape the backend emits for one fund in the memo Data Appendix.
  const HALCYON = [
    "Halcyon Global Fund (Global Macro)",
    "  alpha_ann: 0.0774416 [119m] — (1+monthly α)^12−1, geometric annualization",
    "  annualized_return: 0.0994187 [119m] — CAGR: (∏(1+r))^(12/n)−1",
    "  sharpe: 1.39943 [119m] — monthly excess over 3M T-bill, ×√12, ddof=1",
    "  n_months: 119 [119m] — months of return history",
    "  max_drawdown: -0.0501278 [119m] — wealth-index running-peak depth (decimal)",
  ].join("\n");

  it("parses the header into name + strategy", () => {
    const f = parseAppendixFund(HALCYON)!;
    expect(f.name).toBe("Halcyon Global Fund");
    expect(f.strategy).toBe("Global Macro");
  });

  it("parses each metric line into key/value/months/note", () => {
    const f = parseAppendixFund(HALCYON)!;
    const ar = f.metrics.find((m) => m.key === "annualized_return")!;
    expect(ar.value).toBeCloseTo(0.0994187);
    expect(ar.months).toBe(119);
    expect(ar.note).toBe("CAGR: (∏(1+r))^(12/n)−1");
  });

  it("drops the n_months row (surfaced via the per-metric window instead)", () => {
    const f = parseAppendixFund(HALCYON)!;
    expect(f.metrics.some((m) => m.key === "n_months")).toBe(false);
  });

  it("parses scientific-notation values (e.g. a near-zero return)", () => {
    const f = parseAppendixFund(
      "Ellsworth Global Fund (Global Macro)\n  annualized_return: 8.521e-05 [119m] — CAGR: (∏(1+r))^(12/n)−1",
    )!;
    expect(f.metrics[0].value).toBeCloseTo(8.521e-5);
  });

  it("handles a header with no strategy parens", () => {
    const f = parseAppendixFund("Mystery Fund\n  sharpe: 1.10 [12m] — x")!;
    expect(f.name).toBe("Mystery Fund");
    expect(f.strategy).toBeNull();
  });

  it("returns null when there is no header line", () => {
    expect(parseAppendixFund("  sharpe: 1.10 [12m] — x")).toBeNull();
    expect(parseAppendixFund("")).toBeNull();
  });

  it("parseAppendix maps one block per fund", () => {
    const funds = parseAppendix([
      HALCYON,
      "Umberton Event Fund (Event Driven)\n  sharpe: 1.27419 [10m] — monthly excess over 3M T-bill, ×√12, ddof=1",
    ])!;
    expect(funds.map((f) => f.name)).toEqual(["Halcyon Global Fund", "Umberton Event Fund"]);
  });

  it("parseAppendix returns null if any block is unparseable (caller falls back)", () => {
    expect(parseAppendix([HALCYON, "not a fund block at all"])).toBeNull();
    expect(parseAppendix([])).toBeNull();
  });

  it("the parsed metrics humanise + format cleanly (no snake_case leaks)", () => {
    const f = parseAppendixFund(HALCYON)!;
    for (const m of f.metrics) {
      expect(metricLabel(m.key)).not.toContain("_");
    }
    const ar = f.metrics.find((m) => m.key === "annualized_return")!;
    expect(fmtMetric(ar.key, ar.value)).toBe("+9.94%");
  });
});

describe("compareRows / sortRows", () => {
  const row = (name: string, vals: Record<string, number | null>): SortableRow => ({
    name,
    values: Object.fromEntries(
      Object.entries(vals).map(([k, v]) => [k, v === null ? null : { value: v }]),
    ),
  });
  const rows = [
    row("Bravo", { Sharpe: 1.2 }),
    row("Alpha", { Sharpe: 2.5 }),
    row("Charlie", { Sharpe: null }),
  ];

  it("sorts a metric column descending with nulls last", () => {
    const out = sortRows(rows, "Sharpe", "desc");
    expect(out.map((r) => r.name)).toEqual(["Alpha", "Bravo", "Charlie"]);
  });
  it("sorts a metric column ascending with nulls STILL last", () => {
    const out = sortRows(rows, "Sharpe", "asc");
    expect(out.map((r) => r.name)).toEqual(["Bravo", "Alpha", "Charlie"]);
  });
  it("sorts by name case-insensitively", () => {
    const out = sortRows(rows, "name", "asc");
    expect(out.map((r) => r.name)).toEqual(["Alpha", "Bravo", "Charlie"]);
  });
  it("does not mutate the input", () => {
    const before = rows.map((r) => r.name);
    sortRows(rows, "Sharpe", "desc");
    expect(rows.map((r) => r.name)).toEqual(before);
  });
  it("compareRows treats two nulls as equal", () => {
    const cmp = compareRows("Sharpe", "desc");
    expect(cmp(row("X", { Sharpe: null }), row("Y", { Sharpe: null }))).toBe(0);
  });
});

describe("benchmarkBadge", () => {
  it("joins series · source · window range", () => {
    expect(
      benchmarkBadge({ series: "S&P 500 TR", source: "yahoo", window: ["2016-08", "2026-06"] }),
    ).toBe("S&P 500 TR · yahoo · 2016-08→2026-06");
  });
  it("drops the range when the window is empty", () => {
    expect(benchmarkBadge({ series: "S&P 500 TR", source: "snapshot", window: [null, null] })).toBe(
      "S&P 500 TR · snapshot",
    );
  });
  it("dashes a half-open window end", () => {
    expect(
      benchmarkBadge({ series: "S&P 500 TR", source: "fred", window: ["2016-08", null] }),
    ).toBe("S&P 500 TR · fred · 2016-08→—");
  });
});

describe("rfNote", () => {
  it("echoes a real rf source", () => {
    expect(rfNote("3M T-bill")).toBe("rf: 3M T-bill");
  });
  it("nudges toward a FRED key when the rate is missing", () => {
    expect(rfNote("")).toBe("rf=0 — add FRED key");
    expect(rfNote("rf=0")).toBe("rf=0 — add FRED key");
    expect(rfNote("none")).toBe("rf=0 — add FRED key");
  });
});

describe("heatColor / maxAbs", () => {
  it("returns paper for null, zero scale, or near-zero intensity", () => {
    expect(heatColor(null, 0.1)).toEqual({ background: "var(--paper)", color: "var(--grey)" });
    expect(heatColor(0.05, 0)).toEqual({ background: "var(--paper)", color: "var(--grey)" });
    expect(heatColor(0.0001, 0.1).background).toBe("var(--paper)");
  });
  it("tints positives toward aston and negatives toward clay", () => {
    expect(heatColor(0.1, 0.1).background).toContain("var(--aston)");
    expect(heatColor(-0.1, 0.1).background).toContain("var(--clay)");
  });
  it("scales intensity with magnitude and flips text on dark cells", () => {
    const strong = heatColor(0.1, 0.1); // intensity 1 → ~88% mix
    expect(strong.color).toBe("var(--canvas)");
    const weak = heatColor(0.01, 0.1); // intensity 0.1 → light
    expect(weak.color).toBe("var(--grey)");
  });
  it("maxAbs finds the largest magnitude, ignoring nulls", () => {
    expect(maxAbs([0.02, -0.09, null, 0.04, undefined])).toBeCloseTo(0.09);
    expect(maxAbs([])).toBe(0);
  });
});

describe("buildHeatmap", () => {
  it("pivots flat months/returns into year rows of 12 cells", () => {
    const grid = buildHeatmap(["2024-11", "2024-12", "2025-01"], [0.01, -0.02, 0.03]);
    expect(grid.map((r) => r.year)).toEqual([2024, 2025]);
    expect(grid[0].cells).toHaveLength(12);
    expect(grid[0].cells[10].value).toBeCloseTo(0.01); // Nov 2024
    expect(grid[0].cells[11].value).toBeCloseTo(-0.02); // Dec 2024
    expect(grid[0].cells[0].value).toBeNull(); // Jan 2024 absent
    expect(grid[1].cells[0].value).toBeCloseTo(0.03); // Jan 2025
  });
  it("skips malformed month keys", () => {
    const grid = buildHeatmap(["bad", "2025-13", "2025-06"], [0.1, 0.1, 0.05]);
    expect(grid).toHaveLength(1);
    expect(grid[0].cells[5].value).toBeCloseTo(0.05);
  });
});
