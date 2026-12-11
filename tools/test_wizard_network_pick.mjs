// Picking a scanned Wi-Fi network fills the name, collapses the list, and can reopen it.
import { readFileSync } from 'node:fs';
import assert from 'node:assert';

const html = readFileSync(new URL('../scripts/setup/web/index.html', import.meta.url), 'utf8');
const code = html.slice(html.indexOf('function showNetworks'), html.indexOf("document.getElementById('scan-btn').addEventListener"));
const el = () => ({ kids: [], textContent: '', value: '', set innerHTML(_) { this.kids = []; },
                    appendChild(c) { this.kids.push(c); }, scrollIntoView() {},
                    addEventListener(_, fn) { this.click = fn; } });
const byId = {}, list = el();
const document = { getElementById: (id) => (byId[id] ||= el()), createElement: el };
const show = new Function('document', 'networksEl', code + '\nreturn showNetworks;')(document, list);
show([{ ssid: 'one' }, { ssid: 'two' }, { ssid: 'three' }]);
assert.equal(list.kids.length, 3);
list.kids[1].click();
assert.equal(byId.ssid.value, 'two');
assert.equal(list.kids.length, 1);
list.kids[0].click();
assert.equal(list.kids.length, 3);
console.log('wizard network pick: all passed');
