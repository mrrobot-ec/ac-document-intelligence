"use client";
import { useState } from "react";
import { cn } from "@/lib/cn";
import { KpiCard } from "@/components/patterns/kpi-card";
import type { ValidationIssue, ValidationReport as ValidationReportData } from "@/lib/api/hooks";

function Card({ children }: { children: React.ReactNode }) {
  return <div className="rounded-[13px] border border-linen bg-canvas px-4 py-3.5">{children}</div>;
}

function CardTitle({ children, right }: { children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <h3 className="mb-3 flex items-center text-[13px] font-bold text-forest">
      {children}
      {right && <span className="ml-auto">{right}</span>}
    </h3>
  );
}

/* Severity presentation. fix_applied uses aston (a healed/positive signal). */
const SEVERITY_DOT: Record<ValidationIssue["severity"], string> = {
  blocker: "bg-clay",
  warning: "bg-gold",
  fix_applied: "bg-aston",
};

const GROUP_ORDER: { severity: ValidationIssue["severity"]; label: string }[] = [
  { severity: "blocker", label: "Blockers" },
  { severity: "warning", label: "Warnings" },
  { severity: "fix_applied", label: "Fixes applied" },
];

/** Right-aligned "fund · column · row" meta, omitting absent parts. The fund
 *  is dropped when the detail already opens with it (e.g. "Drummond Long Fund:
 *  no return for 2024-05" + a right-meta "Drummond Long Fund" reads as a stutter). */
function issueMeta(issue: ValidationIssue): string | null {
  const parts: string[] = [];
  if (issue.fund && !issue.detail.startsWith(issue.fund)) parts.push(issue.fund);
  if (issue.column) parts.push(issue.column);
  if (issue.row != null) parts.push(`row ${issue.row}`);
  return parts.length > 0 ? parts.join(" · ") : null;
}

function IssueRow({ issue }: { issue: ValidationIssue }) {
  const meta = issueMeta(issue);
  return (
    <div className="flex items-start gap-2.5 border-b border-linen/70 py-2 text-[12px] last:border-b-0">
      <span className={cn("mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full", SEVERITY_DOT[issue.severity])} />
      <span className="shrink-0 rounded-[5px] bg-paper px-1.5 py-0.5 font-mono text-[10px] font-semibold text-grey/70">
        {issue.rule}
      </span>
      <span className="min-w-0 flex-1 text-grey/75">{issue.detail}</span>
      {meta && <span className="shrink-0 text-right text-[10.5px] text-grey/50">{meta}</span>}
    </div>
  );
}

export function ValidationReport({ report }: { report: ValidationReportData }) {
  // Hides the auto-resolved "Fixes applied" group so the blockers/warnings that
  // still need attention aren't buried under healed noise. Honest label: the
  // toggle only ever hides fixes — warnings and blockers always stay visible.
  const [hideFixes, setHideFixes] = useState(false);
  const hasFixes = report.fixes > 0 || report.issues.some((i) => i.severity === "fix_applied");

  const groups = GROUP_ORDER.map((g) => ({
    ...g,
    items: report.issues.filter((i) => i.severity === g.severity),
  })).filter((g) => g.items.length > 0 && !(hideFixes && g.severity === "fix_applied"));

  return (
    <Card>
      <CardTitle
        right={
          hasFixes ? (
            <button
              type="button"
              onClick={() => setHideFixes((v) => !v)}
              aria-pressed={hideFixes}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-[9px] border px-2.5 py-1 text-[11px] font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-gold",
                hideFixes
                  ? "border-aston/40 bg-aston/10 text-aston"
                  : "border-linen bg-canvas text-grey/65 hover:bg-linen/50",
              )}
            >
              <span className={cn("h-1.5 w-1.5 rounded-full", hideFixes ? "bg-aston" : "bg-grey/30")} />
              Hide fixes
            </button>
          ) : null
        }
      >
        Validation report
      </CardTitle>

      {/* KPI strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <KpiCard label="Funds" value={report.n_funds} />
        <KpiCard label="Returns" value={report.n_returns} />
        <KpiCard label="Blockers" tone={report.blockers > 0 ? "neg" : "none"} value={report.blockers} />
        <KpiCard label="Warnings" value={report.warnings} />
        <KpiCard label="Fixes" value={report.fixes} />
      </div>

      {/* Grouped issues */}
      {groups.length > 0 ? (
        <div className="mt-4 flex flex-col gap-4">
          {groups.map((g) => (
            <div key={g.severity}>
              <div className="mb-1 flex items-center gap-2">
                <span className={cn("h-1.5 w-1.5 rounded-full", SEVERITY_DOT[g.severity])} />
                <span className="eyebrow">{g.label}</span>
                <span className="font-mono text-[10.5px] text-grey/45">{g.items.length}</span>
              </div>
              <div>
                {g.items.map((issue, i) => (
                  <IssueRow key={`${issue.rule}-${i}`} issue={issue} />
                ))}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <p className="mt-4 text-[12px] text-grey/45">No issues to show.</p>
      )}

      {/* Fix-applied changelog */}
      {report.fix_changelog.length > 0 && (
        <details className="mt-4 rounded-[10px] border border-linen bg-paper/60">
          <summary className="flex cursor-pointer items-center gap-2 px-3 py-2 text-[12px] font-medium text-grey/75 outline-none marker:content-none focus-visible:ring-2 focus-visible:ring-gold">
            <span className="text-grey/50">Fix changelog</span>
            <span className="rounded-[5px] bg-aston/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-aston">
              {report.fix_changelog.length}
            </span>
          </summary>
          <div className="border-t border-linen px-3 py-2">
            {report.fix_changelog.map((line, i) => (
              <div key={i} className="py-0.5 font-mono text-[12px] leading-relaxed text-grey/70">
                {line}
              </div>
            ))}
          </div>
        </details>
      )}
    </Card>
  );
}
