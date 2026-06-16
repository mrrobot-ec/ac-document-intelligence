// Text-layer + ground-truth spot checks over the generated corpus.
// Asserts every PDF has a real selectable text layer (the extraction/verification
// pipeline depends on it) and that manifest values appear in the rendered text.
import fs from 'node:fs';
import path from 'node:path';
import pdfParse from 'pdf-parse/lib/pdf-parse.js';

const OUT = path.resolve(import.meta.dirname, '../../sample-data/generated');
const manifest = JSON.parse(fs.readFileSync(path.join(OUT, 'manifest.json'), 'utf8'));

const fmt = (r) => (Math.abs(r) * 100).toFixed(2); // matches display rounding
let pass = 0; const failures = [];

for (const doc of manifest.documents) {
  const buf = fs.readFileSync(path.join(OUT, 'pdfs', doc.file));
  const { text } = await pdfParse(buf);
  const t = text.replace(/\s+/g, ' ');
  const problems = [];
  if (t.length < 300) problems.push(`text layer too small (${t.length} chars)`);
  if (!t.includes(doc.fund.split(' ')[0])) problems.push('fund name missing from text layer');
  if (doc.type === 'factsheet') {
    const est = doc.estimate_cell.displayed;
    if (est != null && !t.includes(fmt(est))) problems.push(`estimate MTD ${fmt(est)} not found`);
    const ytd = doc.ytd_by_year[doc.as_of.slice(0, 4)];
    if (ytd != null && !t.includes(fmt(ytd))) problems.push(`YTD ${fmt(ytd)} not found`);
  }
  if (problems.length) failures.push({ file: doc.file, problems });
  else pass++;
}

console.log(`Text-layer + ground-truth checks: ${pass}/${manifest.documents.length} passed`);
if (failures.length) {
  console.log('FAILURES:');
  for (const f of failures.slice(0, 20)) console.log(' -', f.file, '→', f.problems.join('; '));
  process.exit(1);
}
