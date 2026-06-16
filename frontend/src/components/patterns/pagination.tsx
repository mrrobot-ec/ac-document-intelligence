"use client";
export function Pagination({
  total, limit, offset, onChange,
}: {
  total: number;
  limit: number;
  offset: number;
  onChange: (next: { limit: number; offset: number }) => void;
}) {
  const page = Math.floor(offset / limit);
  const pages = Math.max(1, Math.ceil(total / limit));
  const from = total === 0 ? 0 : offset + 1;
  const to = Math.min(offset + limit, total);
  const go = (p: number) => onChange({ limit, offset: Math.max(0, Math.min(p, pages - 1)) * limit });
  return (
    <div className="flex items-center justify-between border-t border-linen px-4 py-2.5 text-[12px]">
      <span className="tnum text-grey/60">{from}–{to} of {total}</span>
      <div className="flex items-center gap-1">
        <button aria-label="Previous page" className="rounded px-2 py-1 hover:bg-linen disabled:opacity-40" disabled={page <= 0} onClick={() => go(page - 1)}>‹</button>
        <span className="tnum px-2 text-grey/70">{page + 1} / {pages}</span>
        <button aria-label="Next page" className="rounded px-2 py-1 hover:bg-linen disabled:opacity-40" disabled={page >= pages - 1} onClick={() => go(page + 1)}>›</button>
        <select
          className="ml-2 rounded border border-linen bg-canvas px-1.5 py-1 text-[12px]"
          value={limit}
          onChange={(e) => onChange({ limit: Number(e.target.value), offset: 0 })}
        >
          {[25, 50, 100].map((n) => <option key={n} value={n}>{n}/page</option>)}
        </select>
      </div>
    </div>
  );
}
