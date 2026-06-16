# PDF Viewing & Quote Highlighting in React (June 2026)

> **Why this matters (Option A, the provenance panel):** "click a value → see the quote highlighted on the source page" is the killer UX. This pins the library choice, the worker-setup gotcha, the quote-matching normalization trick, and the graceful-degradation ladder.

## Key Takeaways

- **Primary: `react-pdf` (wojtekmaj) v10.4.1** (Feb 2025, actively maintained, MIT, pdf.js-based). Render the single target page in the side panel via `next/dynamic` `{ssr:false}`; highlight via `customTextRenderer`. Avoid `@react-pdf-viewer` — **repo archived March 2026 (EOL)** + commercial license.
- **Worker setup (the classic Next.js problem), solved in the same client module as the components:**
  ```ts
  import { pdfjs } from 'react-pdf';
  pdfjs.GlobalWorkerOptions.workerSrc = new URL('pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).toString();
  ```
  plus `react-pdf/dist/Page/TextLayer.css` + `AnnotationLayer.css` imports (text-layer CSS is mandatory for visible highlights). Next ≥14.1.1.
- **Quote highlighting mechanics:** `customTextRenderer={({ str }) => str.replace(re, '<mark>$&</mark>')}` — but it runs **per text fragment**, so multi-word quotes split across spans silently fail. Mitigation: normalize both sides like pdf.js's own `pdf_find_controller.js` `normalize()` (Unicode NFD, strip combining marks, map ligatures ﬁ→fi, collapse whitespace), match against the page's *joined* text to locate the span range, then mark the overlapping fragments.
- **Graceful-degradation ladder (build top-down, any rung is acceptable):**
  1. Exact-match highlight on the page (normalized)
  2. Page-jump + flash the whole page ("source: page 2") when matching fails
  3. Cut-line fallback: `<iframe src="doc.pdf#page=N">` — `#page=` works in Chrome/Edge/Firefox native viewers; **`#search=` does NOT work in native viewers** (Adobe-only param). If you want free highlighting with zero custom code, embed the Mozilla pdf.js prebuilt `viewer.html` with `#page=N&search=<quote>&phrase=true` — this is exactly what kotaemon (25.5k★, citation-highlighting RAG UI) ships.
- **If extraction ever emits coordinates**, skip text matching: absolutely-positioned overlay divs scaled by render scale — `react-pdf-highlighter` (agentcooper, MIT) packages this `{boundingRect, rects, pageNumber}` model with scroll-to-highlight. (Claude extraction gives quotes/pages, not boxes — so text-match is our path.)
- **Serving PDFs:** route handler streams the blob with `Content-Type: application/pdf`, `ETag` + 304 handling, `Cache-Control: private, no-cache` (gated). Range support optional at factsheet sizes.

## Gotchas (from issue tracker)

- Long phrases split across spans (#212, #379); text-layer child count can diverge from `textContent.items` (#1042).
- Page re-renders only on `pageNumber` change — nudge a re-render when the search term changes.
- npm pages 403'd during research; versions verified from GitHub releases.

## Sources

- [react-pdf README](https://github.com/wojtekmaj/react-pdf/blob/main/packages/react-pdf/README.md) / [releases](https://github.com/wojtekmaj/react-pdf/releases) — v10.4.1 (Feb 2025), worker setup, customTextRenderer (HTML sanitized as of 10.4.1), CSS imports, Next ≥14.1.1.
- [react-pdf issues #1855, #212, #379, #1042](https://github.com/wojtekmaj/react-pdf/issues/1855) — Next worker resolution; fragment-splitting limits.
- [Rendering & Highlighting PDFs with react-pdf (Feb 2026 tutorial)](https://ypyl.github.io/programming/web/development/2026/02/22/Rendering-and-Highlighting-PDFs-in-React-with-react-pdf.html) — worked example incl. coordinate-overlay alternative.
- [pdf.js Viewer options wiki](https://github.com/mozilla/pdf.js/wiki/Viewer-options) / [pdf.js #1875](https://github.com/mozilla/pdf.js/issues/1875) — `#page=`/`#search=&phrase=true` hash params (pdf.js viewer only).
- [pdf.js pdf_find_controller.js](https://github.com/mozilla/pdf.js/blob/master/web/pdf_find_controller.js) — the authoritative `normalize()` (NFD, ligatures, whitespace) to borrow for quote matching.
- [kotaemon](https://github.com/Cinnamon/kotaemon) — 25.5k★, v0.12.0 May 2026; ships citation→PDF-highlight via embedded pdf.js prebuilt viewer (existence proof of the UX).
- [react-pdf-highlighter](https://github.com/agentcooper/react-pdf-highlighter) — MIT coordinate-rect highlighting with scroll-to.
- [react-pdf-viewer releases](https://github.com/react-pdf-viewer/react-pdf-viewer/releases) / [license](https://react-pdf-viewer.dev/license/) — archived Mar 2026, commercial license (pattern reference only).
- [Nutrient embed guide](https://www.nutrient.io/blog/how-to-embed-a-pdf-viewer-in-your-website/) / [tinytip PDF params](https://tinytip.co/tips/html-pdf-params/) — native-viewer `#page` support, `#search` non-support.
- [EmbedPDF](https://www.embedpdf.com/react-pdf-viewer) / [@pdfslick/react](https://www.npmjs.com/package/@pdfslick/react) — modern alternatives (PDFium-WASM / pdf.js+Zustand).
- [Vercel Blob private storage](https://vercel.com/docs/vercel-blob/private-storage) / Next.js #66801, #65477 — serving blobs from route handlers with caching headers.
