import { describe, expect, it } from "vitest";
import { fmtPct, fmtAccounting, fmtUsdCompact, fmtMonth, fmtSignedPct, ytdTone, fmtBytes } from "@/lib/format";

describe("format", () => {
  it("fmtPct renders a decimal fraction as a percent", () => {
    expect(fmtPct(0.0123)).toBe("1.23%");
    expect(fmtPct(-0.0149)).toBe("-1.49%");
    expect(fmtPct(null)).toBe("—");
  });
  it("fmtAccounting wraps negatives in parens, no minus sign", () => {
    expect(fmtAccounting(0.0123)).toBe("1.23%");
    expect(fmtAccounting(-0.0149)).toBe("(1.49%)");
    expect(fmtAccounting(0)).toBe("0.00%");
  });
  it("fmtSignedPct keeps an explicit + for positives", () => {
    expect(fmtSignedPct(0.0123)).toBe("+1.23%");
    expect(fmtSignedPct(-0.0149)).toBe("-1.49%");
  });
  it("fmtUsdCompact renders compact dollars", () => {
    expect(fmtUsdCompact(490_000_000)).toBe("$490M");
    expect(fmtUsdCompact(null)).toBe("—");
  });
  it("fmtMonth formats a YYYY-MM key", () => {
    expect(fmtMonth("2025-01")).toBe("Jan 2025");
  });
  it("fmtBytes renders human-readable sizes", () => {
    expect(fmtBytes(null)).toBe("—");
    expect(fmtBytes(2048)).toBe("2 KB");
    expect(fmtBytes(5_242_880)).toBe("5 MB");
  });
  it("ytdTone maps sign to the brand tone", () => {
    expect(ytdTone(0.01)).toBe("pos");
    expect(ytdTone(-0.01)).toBe("neg");
    expect(ytdTone(0)).toBe("pos");
    expect(ytdTone(null)).toBe("none");
  });
});
