# Synthetic Financial Document Generation — Tooling & Techniques (June 2026)

> **Why this matters (Option A, M1):** the demo's credibility rests on ~20 realistic, varied fund documents. This pins the toolchain (Playwright), the text-layer requirement that the whole verification pipeline depends on, the `.eml` email format, and the seeded data model that makes extraction evals possible.

## Key Takeaways

- **Toolchain: Playwright `chromium` + `page.pdf()`** for factsheet PDFs from HTML templates, server-side charts as PNG `<img>`, seeded data generation in TS. Playwright is the fastest, best-maintained, full-CSS option in 2026 and produces a **real selectable text layer** — the property the quote-verification pipeline depends on.
- **Avoid `@react-pdf/renderer` and any `html2canvas`/`html2pdf.js` path**: react-pdf doesn't consume your HTML/CSS (own flexbox-subset component model — wrong for varied layouts); html2canvas rasterizes → **no text layer → silently breaks extraction verification**.
- Benchmarks (pdf4.dev 2026): Playwright 13ms warm / 59–125KB files vs Puppeteer 58ms / 197KB. wkhtmltopdf deprecated 2023; WeasyPrint has no JS and incomplete Grid.
- **Layout variety is structural, not cosmetic**: vary grid (1 vs 2 column), type system (serif/sans mixes), and **table style — include 2-3 managers with borderless/whitespace-delimited return grids** (the realistic extraction stressor). Drive everything from a per-manager "brand token" object (fonts, accent, table style, negative-number convention: `(2.3%)` vs `-2.3%`, date format, logo SVG monogram seed).
- **Store estimate emails as `.eml` (MIME)**, not bare `.html`: real From/Subject/Date headers + `multipart/alternative` text+HTML body, same numbers in both parts (a free cross-part consistency check). Parse with `mailparser`'s `simpleParser`. Google Drive previews `.eml` (basic).
- **Data realism = seeded one-factor model + enforced internal consistency**: `r_fund = α + β·r_market + idiosyncratic noise` (shared seeded market path; `seedrandom` + Box-Muller). **Derive YTD/cumulative by compounding the monthlies** — printed YTD must equal ∏(1+mᵢ)−1; seed per `${managerId}:${asOfDate}` for byte-identical regeneration.
- **M1 acceptance check**: run `pdf-parse`/`pdftotext` over every generated PDF and assert non-empty text containing known strings (fund name, YTD figure). Empty text = accidentally rasterized.

## Implementation notes

**Playwright PDF call (verified options):**
```ts
const page = await browser.newPage();
await page.setContent(html, { waitUntil: 'networkidle' });  // let chart <img>s load
await page.emulateMedia({ media: 'print' });
await page.pdf({
  path: out, format: 'A4',
  printBackground: true,        // REQUIRED or zebra shading/backgrounds drop
  preferCSSPageSize: true,
  displayHeaderFooter: true,
  headerTemplate: '<div style="font-size:8px;width:100%;text-align:right;padding-right:1cm;">CONFIDENTIAL</div>',
  footerTemplate: '<div style="font-size:8px;width:100%;text-align:center;">Page <span class="pageNumber"></span> of <span class="totalPages"></span></div>',
  margin: { top: '2cm', bottom: '1.5cm', left: '1.5cm', right: '1.5cm' },
});
```
Gotchas: header/footer templates don't inherit page CSS and need explicit inline `font-size` (playwright#14441); pool one browser across the ~20-doc loop; `await page.evaluate(() => document.fonts.ready)` before `pdf()` if using webfonts.

**Print CSS for professional tables:**
```css
@media print {
  tr, .metric-block, .factsheet-section { break-inside: avoid; }
  thead { display: table-header-group; }  /* repeat header across pages */
}
```

**Charts:** server-side PNG via `chartjs-node-canvas` (`renderToBuffer(config)`, deterministic, no external dep) or quickchart.io for zero-infra; embed via `<img>` so they live in the image stream, not the text layer. Logos: per-manager SVG monograms (initials in circle/square, brand accent).

**Seeded correlated returns (one-factor model):**
```ts
const rng = seedrandom(`${managerId}:${asOf}`);
const normal = () => Math.sqrt(-2*Math.log(rng())) * Math.cos(2*Math.PI*rng());
// shared market path (own seed) + per-fund alpha/beta/idioVol per strategy profile
const rFund = alpha + beta * rMkt + idioVol * normal();
// YTD/cumulative/growth-of-$1000 all derived by compounding — never stored independently
```
One rounding rule (2dp at display only) so the grid, YTD cell, chart, and estimate email all reconcile.

**Prior art**: no open "fund factsheet generator" exists (build is ours); lessons from synthetic invoice/financial-table generators (Provectus/Faker, mivertowski/SyntheticData with Benford + referential consistency): realism comes from process models + cross-field consistency, not random fills.

## Sources

- [HTML-to-PDF benchmark 2026 — pdf4.dev](https://pdf4.dev/blog/html-to-pdf-benchmark-2026) — speed/file-size/CSS-support matrix; Playwright recommendation.
- [HTML to PDF in JavaScript — Nutrient](https://www.nutrient.io/blog/html-to-pdf-in-javascript/) — text-layer comparison; flags html2canvas paths as image-based.
- [Playwright Page API](https://playwright.dev/docs/api/class-page) / [Checkly PDF guide](https://www.checklyhq.com/docs/learn/playwright/generating-pdfs/) — `page.pdf()` options, header/footer template classes.
- [playwright#14441](https://github.com/microsoft/playwright/issues/14441) — header/footer inline-style gotcha.
- [MDN break-inside](https://developer.mozilla.org/en-US/docs/Web/CSS/page-break-inside) / [W3Docs table page breaks](https://www.w3docs.com/snippets/html/how-to-handle-page-breaks-when-printing-a-large-html-table.html) — print CSS.
- [QuickChart Sparkline API](https://quickchart.io/documentation/sparkline-api/) / [chartjs-node-canvas](https://github.com/SeanSobey/ChartjsNodeCanvas) — server-side chart PNG.
- [How EML files are structured — Mailisk](https://mailisk.com/blog/how-eml-files-are-structured) / [SigParser raw email guide](https://www.sigparser.com/developers/email-parsing/parse-raw-email) / [nodemailer/mailparser](https://github.com/nodemailer/mailparser) — .eml format + parsing.
- [.eml in Google Drive (Workspace thread)](https://support.google.com/a/thread/1655739/how-to-open-a-eml-file-in-google-drive?hl=en) — Drive previews .eml.
- [Cholesky correlated variables — M. Lisi](https://mlisi.xyz/post/simulating-correlated-variables-with-the-cholesky-factorization/) / [single-factor model (arXiv cond-mat/0006034)](https://arxiv.org/pdf/cond-mat/0006034) / [ts-seedrandom](https://github.com/jurerotar/ts-seedrandom) — seeded correlated series.
- [Provectus synthetic invoices (PDF)](https://provectus.com/wp-content/uploads/2021/11/synthetic_compressed.pdf) / [mivertowski/SyntheticData](https://github.com/mivertowski/SyntheticData) — synthetic financial doc prior art.
