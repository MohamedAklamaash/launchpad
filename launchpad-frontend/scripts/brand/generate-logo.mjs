import fs from 'node:fs';
const out = process.argv[2] ?? "public/brand";
const ring = (cx, cy, r) => `M${cx - r} ${cy}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0`;
const A = { w: 10, d: `${ring(5, 9, 5)}M10 4V14` };
const letters = [
  { w: 7, d: 'M1 0V14H7' },
  A,
  { w: 10, d: 'M0 4V9a5 5 0 0 0 10 0M10 4V14' },
  { w: 10, d: 'M0 4V14M0 9a5 5 0 0 1 10 0V14' },
  { w: 9, d: 'M8.5 6.2A5 5 0 1 0 8.5 11.8' },
  { w: 10, d: 'M0 0V14M0 9a5 5 0 0 1 10 0V14' },
  { w: 10, d: `${ring(5, 9, 5)}M0 4V18` },
  A,
  { w: 10, d: `${ring(5, 9, 5)}M10 0V14` },
];
const GAP = 3.2;
let x = 0;
const parts = letters.map((l) => { const p = `<path transform="translate(${x.toFixed(1)} 0)" d="${l.d}"/>`; x += l.w + GAP; return p; });
const wordW = x - GAP;
const mark = (tile, glyph, pad) => `<rect width="24" height="24" rx="6" fill="${tile}"/><path d="M12 4.6 18 15.2 12 12.4 6 15.2Z" fill="${glyph}" stroke="${glyph}" stroke-width="1.2" stroke-linejoin="round"/><rect x="6.5" y="18" width="11" height="1.8" rx=".9" fill="${pad}"/>`;
const P = { light: { tile: '#191511', glyph: '#fcfbf9', pad: '#70adfb', ink: '#191511' }, dark: { tile: '#f0eeeb', glyph: '#0e0d0b', pad: '#0b66d6', ink: '#f0eeeb' } };
const W = 24 + 9 + wordW + 2, H = 24;
const lockup = (p) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="-1 -1 ${Math.ceil(W + 1)} ${H + 2}" width="${Math.ceil(W + 1) * 2}" height="${(H + 2) * 2}" role="img" aria-label="Launchpad">${mark(p.tile, p.glyph, p.pad)}<g transform="translate(33 5)" fill="none" stroke="${p.ink}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">${parts.join('')}</g></svg>\n`;
const markSvg = (p) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="96" height="96" role="img" aria-label="Launchpad">${mark(p.tile, p.glyph, p.pad)}</svg>\n`;
fs.writeFileSync(`${out}/launchpad-mark-light.svg`, markSvg(P.light));
fs.writeFileSync(`${out}/launchpad-mark-dark.svg`, markSvg(P.dark));
fs.writeFileSync(`${out}/launchpad-lockup-light.svg`, lockup(P.light));
fs.writeFileSync(`${out}/launchpad-lockup-dark.svg`, lockup(P.dark));
console.log(W, wordW);
