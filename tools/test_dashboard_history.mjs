// Runs the dashboard's history-chart script against a stub DOM: catches script errors and checks
// the tiles, sock-state shading, movement ticks, gap breaking and time axis. It does not check layout.
import { readFileSync } from 'node:fs';
import assert from 'node:assert';

const html = readFileSync(new URL('../scripts/web/index.html', import.meta.url), 'utf8');
const code = html.slice(html.indexOf('// ---- History charts ----'), html.indexOf("document.getElementById('range-row')"));

function el(tag) {
  const e = {
    tag, attrs: {}, kids: [], style: {}, textContent: '', _html: '',
    set innerHTML(v) { this._html = v; this.kids = []; }, get innerHTML() { return this._html; },
    setAttribute(k, v) { this.attrs[k] = v; }, appendChild(c) { this.kids.push(c); }, insertBefore(c) { this.kids.unshift(c); }, get firstChild() { return this.kids[0]; }, addEventListener() {},
    getBoundingClientRect: () => ({ width: 400, height: 56, left: 0 }),
  };
  return e;
}
const byId = {};
const blocks = ['hr', 'oxy', 'move_val'].map(metric => {
  const parts = { 'svg': el('svg'), '.chart-tooltip': el('div'), '.chart-empty': el('div') };
  const wrap = { ...el('div'), querySelector: q => parts[q] };
  return { dataset: { metric }, svg: parts.svg, querySelector: () => wrap };
});
const document = {
  getElementById: id => (byId[id] ||= el(id)),
  querySelectorAll: () => blocks,
  createElementNS: (_, tag) => el(tag),
  createElement: el,
};

const now = Date.now() / 1000;
const row = (ago, o) => ({ ts: now - ago, hr: 140, oxy: 98, move_val: 0, wear: 0, battery_vol: 80, rssi: -60, charge: null, ...o });
const samples = [row(3000), row(2910), row(2820, { move_val: 2 }),
                 row(1200, { hr: 0, oxy: 0, wear: 1, charge: 1 }), row(1110, { wear: 18 }), row(1020, { wear: 2 })];

const run = new Function('document', 'setInterval', 'samples',
  code + '\nrenderAllCharts(samples); lastSamples = samples; renderTiles();');
run(document, () => {}, samples);

const paths = blocks[0].svg.kids.filter(k => k.tag === 'path');
assert.equal(paths.length, 2, 'heart rate line breaks at the long gap');
const ticks = blocks[2].svg.kids.filter(k => k.tag === 'line' && k.attrs['stroke-width'] === 2);
assert.equal(ticks.length, 1, 'one tick for the one movement sample');
const shade = blocks[0].svg.kids.filter(k => k.tag === 'rect' && k.attrs.opacity === 0.16).map(k => k.attrs.fill);
assert.deepEqual(shade.sort(), ['#3987e5', '#6b7280', '#fab219'], 'non-worn states shade the heart-rate chart, worn stays clear');
assert.match(byId.telem.innerHTML, /Poor fit[\s\S]*17 min ago/);
assert.match(byId.telem.innerHTML, /stale/);
assert.ok(byId['time-axis'].kids.length >= 2);

// Long range: many samples collapse to a min-max band plus an average line.
const many = Array.from({ length: 2000 }, (_, i) => row(600000 - i * 300, { hr: 120 + (i % 50), oxy: 96 + (i % 4) }));
new Function('document', 'setInterval', 'many', code + '\ncurrentMinutes = 10080; renderAllCharts(many);')(document, () => {}, many);
const hr = blocks[0].svg.kids;
assert.ok(hr.some(k => k.tag === 'path' && k.attrs.opacity === 0.25), 'min-max band drawn on long ranges');
assert.ok(hr.filter(k => k.tag === 'text').length >= 5, 'axis labels plus peak and trough');
console.log('dashboard history: all passed');
