// Test kéo thả THẬT qua Chrome (CDP Input.dispatchDragEvent), không phải sự kiện JS giả lập.
// Cần server đang chạy ở chế độ MOCK và Chrome/Chromium trên máy.
//   MOCK_GEMINI=1 uvicorn app.main:app --port 8099      (hoặc container MOCK)
//   npm i --no-save playwright-core
//   BASE_URL=http://localhost:8099 CHROME_PATH=/usr/bin/google-chrome node tests/ui_drop_test.mjs
import { chromium } from 'playwright-core';
import fs from 'fs';
import os from 'os';
import path from 'path';

const BASE = process.env.BASE_URL || 'http://localhost:8099';
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'drop-test-'));
// ảnh PNG 1x1 hợp lệ, thêm byte rác ở cuối để mỗi file có nội dung khác nhau (không trúng cache)
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64');
const mk = (name, extra = name) => { const p = path.join(tmp, name); fs.writeFileSync(p, Buffer.concat([png, Buffer.from(extra)])); return p; };
const empty = path.join(tmp, 'Rong.jpg'); fs.writeFileSync(empty, '');
const mov = path.join(tmp, 'Clip.MOV'); fs.writeFileSync(mov, 'not really a video');

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || '/usr/bin/google-chrome' });
const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
const page = await ctx.newPage();
const cdp = await ctx.newCDPSession(page);
const errors = [];
page.on('pageerror', e => errors.push(e.message));
let gradeRequests = 0;
page.on('request', r => { if (r.method() === 'POST' && /\/api\/(grammar|speaking)$/.test(r.url())) gradeRequests++; });
await page.goto(BASE);
await page.waitForTimeout(800);

const cards = () => page.evaluate(() => document.querySelectorAll('#cards .card').length);
const overlayShown = () => page.evaluate(() => { const el = document.querySelector('#dropOverlay'); return !!el && !el.hidden; });
// dragOperationsMask: copy=1, link=2, move=16. Nguồn thật (trình quản lý file, Zalo...) có thể chỉ cho phép move/link.
async function drop(x, y, files, { items = [], mask = 1 } = {}) {
  const data = { items, files, dragOperationsMask: mask };
  await cdp.send('Input.dispatchDragEvent', { type: 'dragEnter', x, y, data });
  await cdp.send('Input.dispatchDragEvent', { type: 'dragOver', x, y, data });
  const during = await overlayShown();
  await cdp.send('Input.dispatchDragEvent', { type: 'drop', x, y, data });
  await page.waitForTimeout(700);
  return during;
}
const center = sel => page.$eval(sel, el => { el.scrollIntoView({ block: 'center' }); const r = el.getBoundingClientRect(); return [r.x + Math.min(r.width / 2, 300), r.y + r.height / 2]; });

let failed = 0;
const check = (name, ok, info = '') => { console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${info ? ' · ' + info : ''}`); if (!ok) failed++; };

for (const [name, mask] of [['link', 2], ['move', 16], ['copy|link|move', 19]]) {
  const before = await cards();
  await drop(...await center('#drop'), [mk('mask-' + mask + '.png')], { mask });
  check(`nguồn kéo chỉ cho phép ${name}`, await cards() === before + 1);
}

let n = await cards();
const shown = await drop(...await center('#drop'), [mk('A.png')]);
check('thả vào khung nét đứt', await cards() === n + 1);
check('lớp phủ hiện khi đang kéo, ẩn sau khi thả', shown && !(await overlayShown()));

await page.waitForTimeout(500);
check('hiện version ở đầu trang', /^v\d+\.\d+\.\d+$/.test(await page.textContent('#verBtn')), await page.textContent('#verBtn'));
await page.click('#verBtn');
check('bấm version: mở ghi chú phát hành', await page.$eval('#relNotes', d => d.open) && /Ghi chú phát hành/.test(await page.textContent('#rnBody')) && await page.$$eval('#rnBody li', l => l.length) > 3);
await page.click('#rnClose');
check('banner trả phí: hiện khi chọn AI trả phí, ẩn khi miễn phí', await page.evaluate(() => {
  const was = provCurrent; provCurrent = 'alibaba'; renderPaidBanner(); const on = !$('#paidBanner').hidden && /trả phí/.test($('#paidBanner').textContent);
  provCurrent = 'gemini'; renderPaidBanner(); const off = $('#paidBanner').hidden; provCurrent = was; renderPaidBanner(); return on && off; }));
check('thả file chưa gửi chấm ngay (chờ bấm nút)', gradeRequests === 0 && /\(\d+ bài\)/.test(await page.textContent('#startBtn')), `${gradeRequests} request`);
// tên học sinh bắt buộc: chưa chọn thì không chấm, "Không tên" nằm đầu danh sách gợi ý
await page.click('#startBtn');
await page.waitForTimeout(300);
check('chưa chọn học sinh: không gửi chấm, báo và đưa con trỏ về ô tên', gradeRequests === 0 && /Chưa chọn học sinh/.test(await page.textContent('#toast'))
  && await page.evaluate(() => document.activeElement.id === 'stuInp' && document.activeElement.classList.contains('need')));
check('"Không tên" nằm đầu danh sách gợi ý', /^Không tên/.test(await page.$eval('#acBox:not([hidden]) div', d => d.textContent)));
await page.click('#acBox div.none');
check('chọn "Không tên" áp dụng cho mọi card, bỏ viền đỏ', (await page.$$eval('#cards .card .student', s => s.map(x => x.value))).every(v => v === 'Không tên')
  && !(await page.$('input.need')));
await page.click('#startBtn');
await page.waitForFunction(() => document.querySelector('#cards .card .msg'), null, { timeout: 15000 });
await page.waitForFunction(() => document.querySelector('#cards canvas')?.dataset.layout, null, { timeout: 15000 });
const meta = await page.$eval('#cards .card:has(canvas) .meta', m => m.textContent);
check('ghi chú giờ chấm có model và miễn phí / trả phí', /^Chấm lúc .* bằng Gemini mock miễn phí · /.test(meta), meta);
check('card: model chưa có giá thì báo', /chưa có giá/.test(meta), meta);
check('tag miễn phí trên card to, nền đậm', await page.$eval('#cards .card .meta .tag.free.fee', t => parseFloat(getComputedStyle(t).fontSize) >= 14 && getComputedStyle(t).color === 'rgb(255, 255, 255)'));
check('"Không tên": ảnh không ghi tên, ẩn ô tick ghi tên', await page.$eval('#cards .card:has(canvas)', c => c.querySelector('canvas').dataset.nameRect === '' && c.querySelector('.name-opt').hidden));
check('bấm "Bắt đầu chấm" thì mới gửi chấm', gradeRequests > 0 && await page.$eval('#startBtn', b => b.disabled));
await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
n = await cards();
await drop(640, 400, [mk('B.png')]);
check('cuộn xuống rồi thả vào vùng card', await cards() === n + 1);

n = await cards();
await drop(...await center('#cards textarea'), [mk('C.png')]);
check('thả vào ô nhận xét', await cards() === n + 1);

n = await cards();
await drop(...await center('.classbar'), [mk('D.png')]);
check('thả vào dòng "Lớp:" ngay dưới khung', await cards() === n + 1);

n = await cards();
await drop(...await center('#inbox'), [mk('E.png'), mk('F.png')]);
check('thả 2 file vào khu vực thư mục theo dõi', await cards() === n + 2);

n = await cards();
await drop(640, 300, [mov]);
check('file .MOV được nhận là bài phát âm', await cards() === n + 1 && await page.$eval('#cards .card .tag', t => t.textContent) === 'Phát âm');

n = await cards();
await drop(640, 300, [empty]);
const t1 = await page.textContent('#toast');
check('file rỗng bị bỏ qua và có thông báo', await cards() === n && /rỗng/.test(t1), t1);

n = await cards();
await drop(...await center('#drop'), [], { items: [{ mimeType: 'text/uri-list', data: 'https://example.com/a.jpg' }] });
const t2 = await page.textContent('#toast');
check('kéo link (không có file) có thông báo', await cards() === n && /Không nhận được file/.test(t2), t2);

// ---- PDF: mỗi trang thành một card ảnh ----
{
  const objs = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 420] >>', '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 420] >>'];
  let pdf = '%PDF-1.4\n'; const offs = [];
  objs.forEach((o, i) => { offs.push(pdf.length); pdf += `${i + 1} 0 obj\n${o}\nendobj\n`; });
  const xref = pdf.length;
  pdf += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n` + offs.map(o => String(o).padStart(10, '0') + ' 00000 n \n').join('')
    + `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  await page.click('#clear');
  await page.setInputFiles('#picker', { name: 'Phieu bai tap.pdf', mimeType: 'application/pdf', buffer: Buffer.from(pdf) });
  await page.waitForFunction(() => document.querySelectorAll('#cards .card').length === 2, null, { timeout: 10000 });
  const pdfNames = await page.$$eval('#cards .card .name', n => n.map(x => x.textContent));
  check('PDF 2 trang: 2 card ảnh, trang 1 nằm dưới (thả trước)', pdfNames.join('|') === 'Phieu bai tap - trang 2.jpg|Phieu bai tap - trang 1.jpg'
    && await page.$$eval('#cards .card .tag.k-grammar', t => t.length) === 2, pdfNames.join('|'));
  await page.setInputFiles('#picker', { name: 'hong.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4 rac') });
  await page.waitForFunction(() => /hong\.pdf: Không đọc được file PDF/.test(document.querySelector('#toast').textContent), null, { timeout: 10000 });
  check('PDF hỏng: báo lỗi, không thêm card', await cards() === 2);
}

// ---- đồng bộ lớp + tên học sinh trên các card kéo thả ----
await page.click('#clear');
await drop(640, 300, [mk('S1.png'), mk('S2.png'), mk('S3.png')]);
await page.fill('#stuInp', 'Bảo Anh');
let names = await page.$$eval('#cards .card .student', s => s.map(x => x.value));
check('tên ở thanh trên áp dụng cho mọi card', names.length === 3 && names.every(v => v === 'Bảo Anh'), names.join('|'));
check('lớp + tên trên card kéo thả chỉ để xem', await page.$$eval('#cards .card', cs => cs.every(c => c.querySelector('.card-cls').disabled && c.querySelector('.student').readOnly)));
await page.click('#cards .card:nth-child(2) .student');
check('bấm vào ô tên trên card: không hiện gợi ý', await page.$eval('#acBox', b => b.hidden));
await page.fill('#stuInp', '');
await page.click('#startBtn');
check('chưa có tên: không chấm, con trỏ về ô tên ở thanh trên', await page.$$eval('#cards .card .waiting', w => w.length) === 3
  && await page.evaluate(() => document.activeElement.id === 'stuInp'));
await page.keyboard.press('Escape');
await page.fill('#stuInp', 'Na');
names = await page.$$eval('#cards .card .student', s => s.map(x => x.value));
check('đổi tên ở thanh trên thì mọi card đổi theo', names.every(v => v === 'Na'), names.join('|'));
const clsVal = await page.$$eval('#clsSel option', o => o[2].value);
await page.selectOption('#clsSel', clsVal);
let cls = await page.$$eval('#cards .card .card-cls', s => s.map(x => x.value));
check('đổi lớp ở thanh trên, mọi card đổi theo', cls.every(v => v === clsVal), cls.join('|'));
const clsVal2 = await page.$$eval('#clsSel option', o => o[3].value);
check('đổi lớp/tên khi chưa chấm: card vẫn chờ, không gửi chấm', await page.$$eval('#cards .card .waiting', w => w.length) === 3);
let before = gradeRequests;
await page.click('#startBtn');
await page.waitForFunction(() => document.querySelectorAll('#cards .card .msg').length === 3, null, { timeout: 15000 });
check('chấm 3 bài sau khi bấm nút', gradeRequests === before + 3);
// card đã chấm: đổi lớp -> hỏi chấm lại
let asked = '';
page.once('dialog', d => { asked = d.message(); d.accept(); });
before = gradeRequests;
await page.selectOption('#clsSel', '');
await page.waitForFunction(() => document.querySelectorAll('#cards .card .msg').length === 3 && !document.querySelector('#cards .spinner'), null, { timeout: 15000 });
check('đổi lớp khi đã chấm: hỏi rồi chấm lại', /Chấm lại 3 bài/.test(asked) && gradeRequests === before + 3, asked);

// ---- tên file dài không làm đầu card xuống dòng ----
await page.click('#clear');
await drop(640, 300, [mk('2aOboRJvhIn4m0I80Bzw3JeuKKf2ORniLj9V1BHk-ten-file-rat-dai-tai-ve-tu-zalo.png')]);
const head = await page.$eval('#cards .card-head', h => { const m = [...h.children].filter(c => c.offsetWidth).map(c => { const r = c.getBoundingClientRect(); return r.top + r.height / 2; });
  return { spread: Math.max(...m) - Math.min(...m), full: h.querySelector('.name').title }; });
check('tên file dài: đầu card vẫn nằm trên một dòng, rê chuột thấy tên đầy đủ', head.spread < 5 && /zalo\.png$/.test(head.full), JSON.stringify(head));
await (await page.$('#cards .card')).screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'long-name.png') });

// ---- nút "Sửa đáp án" đỏ khi lớp đang chọn có đáp án ----
{
  const [a, b] = [clsVal, clsVal2];
  const put = (c, s, g) => page.request.put(`${BASE}/api/classes/${encodeURIComponent(c)}`, { data: { speaking_answer: s, grammar_answer: g } });
  await put(a, '', ''); await put(b, '', '1. goes');
  await page.evaluate(() => loadClasses());
  await page.click('#clear');
  const red = () => page.$eval('#ansToggle', x => x.classList.contains('has-ans'));
  await page.selectOption('#clsSel', b); const r1 = await red();
  await page.selectOption('#clsSel', a); const r2 = await red();
  await page.selectOption('#clsSel', b); const r3 = await red();
  await page.selectOption('#clsSel', ''); const r4 = await red();
  check('nút Sửa đáp án đổi màu đúng khi đổi lớp', r1 && !r2 && r3 && !r4, [r1, r2, r3, r4].join('|'));
  await page.selectOption('#clsSel', a);
  await page.click('#ansToggle');
  await page.fill('#ansSpeaking', 'This is my pen.');
  await page.selectOption('#clsSel', b); await page.selectOption('#clsSel', ''); await page.waitForTimeout(500);
  const r5 = await red();
  await page.selectOption('#clsSel', a); const r6 = await red();
  await page.fill('#ansSpeaking', ''); await page.waitForTimeout(1500);
  check('nhập / xoá đáp án thì nút đổi màu theo', !r5 && r6 && !(await red()), [r5, r6, await red()].join('|'));
  await page.click('#ansClose');
  await put(b, '', '');
  await page.evaluate(() => loadClasses());
  await page.selectOption('#clsSel', '');
}

// ---- ghi tên học sinh lên ảnh, không đè lên chữ ----
async function makeImage(fill) {
  const b64 = await page.evaluate(fill => {
    const c = document.createElement('canvas'); c.width = 1000; c.height = 800;
    const x = c.getContext('2d'); x.fillStyle = '#fafafa'; x.fillRect(0, 0, 1000, 800);
    x.fillStyle = '#222'; x.font = '28px sans-serif';
    const ink = [];
    const write = (tx, ty) => { x.fillText('She go to school every day', tx, ty); ink.push([tx, ty - 26, 360, 34]); };
    if (fill) { for (let y = 40; y < 800; y += 36) for (let tx = 0; tx < 1000; tx += 330) write(tx, y); }
    else { write(620, 60); write(20, 60); write(620, 760); write(20, 300); write(300, 500); }  // chữ ở góc trên phải, trên trái, dưới phải
    window.__ink = ink;
    return c.toDataURL('image/png').split(',')[1];
  }, fill);
  return Buffer.from(b64, 'base64');
}
await page.click('#clear');
await page.fill('#stuInp', 'Nguyễn Bảo Anh');
await page.setInputFiles('#picker', { name: 'bai-viet.png', mimeType: 'image/png', buffer: await makeImage(false) });
await page.click('#startBtn');
await page.waitForFunction(() => document.querySelector('#cards canvas')?.dataset.nameRect, null, { timeout: 15000 });
const placed = await page.evaluate(() => {
  const c = document.querySelector('#cards canvas'), r = JSON.parse(c.dataset.nameRect), s = c.width / 1000;
  const hit = ([x, y, w, h]) => !(r.x + r.w <= x * s || x * s + w * s <= r.x || r.y + r.h <= y * s || y * s + h * s <= r.y);
  return { r, overlap: window.__ink.filter(hit).length, scale: s };
});
check('tên học sinh không đè lên chữ trong ảnh', placed.overlap === 0 && placed.r.band === 0, JSON.stringify(placed.r));
check('tên học sinh to hơn chữ đáp án', placed.r.fs > Math.max(...placed.r.answerFs));
const px = await page.$eval('#cards canvas', (c, r) => { const g = (x, y) => [...c.getContext('2d').getImageData(x, y, 1, 1).data].slice(0, 3).join();
  return { corner: g(r.x + 1, r.y + 1), edge: g(r.x + r.w / 2, r.y + 3) }; }, placed.r);
check('khung tên nền đỏ, bo góc', px.edge === '225,29,39' && px.corner !== '225,29,39', JSON.stringify(px));
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'name.png') });
check('góc trên phải có chữ nên tên chuyển sang chỗ khác', !(placed.r.y < 100 && placed.r.x > 500 * placed.scale));
{ // xem ảnh gốc: mở tab mới, ảnh cùng kích thước, không có nét đỏ; bấm lại dùng lại tab đó
  const redCount = (pg, sel) => pg.$eval(sel, el => { const c = document.createElement('canvas'); c.width = el.naturalWidth || el.width; c.height = el.naturalHeight || el.height;
    const x = c.getContext('2d'); x.drawImage(el, 0, 0); const p = x.getImageData(0, 0, c.width, c.height).data; let red = 0;
    for (let i = 0; i < p.length; i += 4) if (p[i] > 180 && p[i + 1] < 90 && p[i + 2] < 90) red++;
    return { w: c.width, h: c.height, red }; });
  const [tab] = await Promise.all([ctx.waitForEvent('page', { timeout: 5000 }), page.click('#cards .orig-img')]);
  await tab.waitForFunction(() => document.querySelector('img')?.naturalWidth > 0);
  const o = await redCount(tab, 'img'), g = await redCount(page, '#cards canvas');
  check('xem ảnh gốc: tab mới, cùng kích thước, không có nét đỏ', o.w === g.w && o.h === g.h && o.red === 0 && g.red > 0, JSON.stringify({ o, g }));
  const tabs = ctx.pages().length;
  await page.click('#cards .orig-img');
  await page.waitForTimeout(500);
  check('bấm lại "Xem ảnh gốc": dùng lại tab cũ, trang chấm giữ nguyên', ctx.pages().length === tabs && await cards() === 1);
  await tab.close();
  await page.bringToFront();
}
await page.fill('#stuInp', '');
check('xoá tên thì ảnh không còn khung tên', await page.$eval('#cards canvas', c => c.dataset.nameRect) === '');
await page.fill('#stuInp', 'An');
await page.click('#clear');
await page.setInputFiles('#picker', { name: 'kin-chu.png', mimeType: 'image/png', buffer: await makeImage(true) });
await page.click('#startBtn');
await page.waitForFunction(() => document.querySelector('#cards canvas')?.dataset.nameRect, null, { timeout: 15000 });
const full = await page.$eval('#cards canvas', c => ({ r: JSON.parse(c.dataset.nameRect), h: c.height }));
check('ảnh kín chữ: thêm dải trắng phía trên để ghi tên', full.r.band > 0 && full.r.y + full.r.h <= full.r.band, JSON.stringify(full));
await page.$eval('#cards .card .corr-list', l => l.querySelectorAll('input[type=checkbox]').forEach(c => c.click()));
check('bỏ chọn hết lỗi thì không ghi tên', await page.$eval('#cards canvas', c => c.dataset.nameRect) === '');
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'name-full.png') });

// ---- tên to ≈1,5 lần chữ đáp án, gần tâm ảnh; lỗi sát nhau thì chữ đáp án ra chỗ trống + mũi tên ----
check('tên học sinh to rõ hơn chữ đáp án (≥1,2 lần)', placed.r.fs >= 1.2 * Math.min(...placed.r.answerFs), JSON.stringify(placed.r));
check('tên học sinh nằm gần giữa ảnh theo chiều ngang', Math.abs(placed.r.x + placed.r.w / 2 - 500 * placed.scale) < 250 * placed.scale, JSON.stringify(placed.r));
const crowdedImg = Buffer.from(await page.evaluate(() => {
  const c = document.createElement('canvas'); c.width = 1200; c.height = 900;
  const x = c.getContext('2d'); x.fillStyle = 'rgb(120,160,235)'; x.fillRect(0, 0, 1200, 900);
  return c.toDataURL('image/png').split(',')[1];
}), 'base64');
await page.click('#clear');
await page.fill('#stuInp', 'Bin');
await page.setInputFiles('#picker', { name: 'sat-nhau.png', mimeType: 'image/png', buffer: crowdedImg });
await page.click('#startBtn');
await page.waitForFunction(() => document.querySelector('#cards canvas')?.dataset.nameRect, null, { timeout: 15000 });
const crowd = await page.$eval('#cards canvas', c => {
  const hit = (a, b) => a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3];
  const L = JSON.parse(c.dataset.layout), n = JSON.parse(c.dataset.nameRect), nr = [n.x, n.y - n.band, n.w, n.h];
  const rects = L.map(i => i.rect).filter(Boolean), boxes = L.map(i => i.box);
  return {
    n: L.length, arrows: L.filter(i => i.arrow).length,
    textOnBox: rects.filter(r => boxes.some(b => hit(r, b))).length,
    textOnText: rects.filter((r, i) => rects.some((o, j) => i !== j && hit(r, o))).length,
    nameOn: [...rects, ...boxes].filter(r => hit(r, nr)).length,
    arrowCross: L.filter(i => i.arrow).filter(i => boxes.some(b => b !== i.box && [0.25, 0.5, 0.75].some(t => {
      const p = [i.arrow[0][0] + (i.arrow[1][0] - i.arrow[0][0]) * t, i.arrow[0][1] + (i.arrow[1][1] - i.arrow[0][1]) * t];
      return p[0] > b[0] && p[0] < b[0] + b[2] && p[1] > b[1] && p[1] < b[1] + b[3]; }))).length,
  };
});
check('lỗi sát nhau: có mũi tên chỉ từ đáp án sang lỗi', crowd.n === 5 && crowd.arrows >= 1, JSON.stringify(crowd));
const nums = await page.$eval('#cards canvas', c => JSON.parse(c.dataset.layout).map(i => [!!i.arrow, i.text]));
check('chữ đáp án dời ra xa (có mũi tên) ghi số câu trước, chữ cạnh lỗi thì không', nums.every(([a, t]) => a === /^\d\. /.test(t)), JSON.stringify(nums));
check('danh sách lỗi ghi số câu', (await page.$$eval('#cards .corr b', b => b.map(x => x.textContent))).filter(t => /^Câu \d:$/.test(t)).length === 5);
check('lỗi sát nhau: chữ đáp án không đè khung lỗi hay chữ đáp án khác', crowd.textOnBox === 0 && crowd.textOnText === 0, JSON.stringify(crowd));
check('mũi tên không cắt ngang khung lỗi khác', crowd.arrowCross === 0, JSON.stringify(crowd));
check('tên học sinh không đè khung lỗi, chữ đáp án', crowd.nameOn === 0, JSON.stringify(crowd));
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'crowded.png') });

// ---- trắc nghiệm: khoanh lựa chọn đúng, không ghi chữ; 2 câu bỏ trống cùng hàng không gộp; chọn sai; lựa chọn sát nhau -> mũi tên ----
{
  const mcImg = Buffer.from(await page.evaluate(() => {
    const c = document.createElement('canvas'); c.width = 1200; c.height = 900;
    const x = c.getContext('2d'); x.fillStyle = 'rgb(230,60,230)'; x.fillRect(0, 0, 1200, 900);
    return c.toDataURL('image/png').split(',')[1];
  }), 'base64');
  await page.click('#clear');
  await page.setInputFiles('#picker', { name: 'trac-nghiem.png', mimeType: 'image/png', buffer: mcImg });
  await page.click('#startBtn');
  await page.waitForFunction(() => document.querySelector('#cards canvas')?.dataset.layout, null, { timeout: 15000 });
  const L = await page.$eval('#cards canvas', c => JSON.parse(c.dataset.layout));
  const ptr = L.filter(i => i.pointer);
  const ch = L.filter(i => i.choice);
  check('trắc nghiệm (bỏ trống + chọn sai): 3 khung riêng quanh lựa chọn đúng, không ghi chữ đáp án',
    ch.length === 3 && ch.every(i => !i.pointer && !i.text && !i.rect && !i.arrow) && L.filter(i => !i.pointer).length === 3, JSON.stringify(L));
  check('lựa chọn sát nhau: không khung, mũi tên từ chữ đáp án chỉ vào lựa chọn đúng (đủ dài)', ptr.length === 1 && !!ptr[0].arrow
    && Math.hypot(ptr[0].arrow[0][0] - ptr[0].arrow[1][0], ptr[0].arrow[0][1] - ptr[0].arrow[1][1]) >= ptr[0].rect[3] && ptr[0].text === '6. an', JSON.stringify(ptr));
  const sel = await page.$$eval('#cards .corr .muted', m => m.map(x => x.textContent).filter(t => t === 'Chưa chọn').length);
  check('danh sách lỗi ghi "Chưa chọn"', sel === 3, String(sel));
  await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'trac-nghiem.png') });
}

// ---- quản lý lớp + học sinh + gợi ý tên ----
await page.click('#clear');
await page.click('#clsMgrToggle');
await page.fill('#clsNew', 'Lop Test UI');
await page.press('#clsNew', 'Enter');
await page.waitForFunction(() => [...document.querySelectorAll('#clsList .nm')].some(n => n.textContent === 'Lop Test UI'));
check('thêm lớp bằng Enter', await page.$eval('#clsList .cls-item.sel .nm', n => n.textContent) === 'Lop Test UI');
await page.fill('#stuList', 'Bin Nguyễn\nTôm\n\n1. Anh Thư\nbin nguyễn');
await page.click('#stuSave');
await page.waitForFunction(() => document.querySelector('#clsList .cls-item.sel .cnt').textContent === '3 HS');
check('lưu danh sách học sinh (chỉ từ đầu tiên, bỏ dòng trống, số thứ tự, tên trùng)', await page.inputValue('#stuList') === 'Bin\nTôm\nAnh', await page.inputValue('#stuList'));
await page.click('#clsList .cls-item.sel .ren');
await page.fill('#clsList .cls-item.sel input', 'Lop UI 2');
await page.press('#clsList .cls-item.sel input', 'Enter');
await page.waitForFunction(() => [...document.querySelectorAll('#clsList .nm')].some(n => n.textContent === 'Lop UI 2'));
check('đổi tên lớp ngay trong danh sách', await page.$eval('#clsList .cls-item.sel .cnt', n => n.textContent) === '3 HS');
const uiCls = await page.$eval('#clsList .cls-item.sel', i => i.dataset.id);
check('ID lớp là tên lớp', uiCls === 'Lop UI 2', uiCls);
// lớp thứ hai có đáp án riêng, dùng để kiểm tra tự chọn lớp theo học sinh
await page.evaluate(async () => {
  await fetch('/api/classes', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Lop UI 3' }) });
  await fetch('/api/classes/Lop%20UI%203', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ students: 'Zed\nBin', grammar_answer: 'Dap an lop 3' }) });
});
await page.evaluate(() => loadClasses());
await page.selectOption('#clsSel', uiCls);
await drop(...await center('#drop'), [mk('AC1.png'), mk('AC2.png')]);
await page.fill('#stuInp', '');
await page.click('#stuInp');
await page.keyboard.type('to');
let sug = await page.$$eval('#acBox:not([hidden]) div', d => d.map(x => x.textContent));
check('gõ không dấu "to" gợi ý "Tôm" (kèm tên lớp)', sug[0] === 'TômLop UI 2', sug.join('|'));
await page.fill('#stuInp', '');
await page.keyboard.type('bin');
sug = await page.$$eval('#acBox:not([hidden]) div', d => d.map(x => x.textContent));
check('học sinh có ở 2 lớp: 2 dòng gợi ý, lớp đang chọn lên đầu', sug[0] === 'BinLop UI 2' && sug[1] === 'BinLop UI 3', sug.join('|'));
await page.keyboard.press('ArrowDown');
await page.keyboard.press('Enter');
names = await page.$$eval('#cards .card .student', s => s.map(x => x.value));
let cls2 = await page.$$eval('#cards .card .card-cls', s => s.map(x => x.value));
check('chọn "Bin · Lop UI 3": thanh trên + mọi card kéo thả đổi tên và lớp', names.length === 2 && names.every(v => v === 'Bin')
  && await page.inputValue('#clsSel') === 'Lop UI 3' && cls2.every(v => v === 'Lop UI 3') && await page.$eval('#acBox', b => b.hidden), names.join('|') + ' / ' + cls2.join('|'));
check('đổi lớp theo học sinh thì đáp án lớp đó được nạp', await page.inputValue('#ansGrammar') === 'Dap an lop 3' && /ngữ pháp ✓ có/.test(await page.textContent('#ansInfo')));
await page.fill('#stuInp', '');
await page.keyboard.type('Tôm');
await page.keyboard.press('Tab');
check('gõ tay đủ tên chỉ có ở 1 lớp rồi rời ô: tự chọn lớp đó', await page.inputValue('#clsSel') === uiCls && await page.inputValue('#ansGrammar') === '');
await page.fill('#stuInp', '');
await page.click('#stuInp');
await page.keyboard.type('Hoàng Long');
sug = await page.$$eval('#acBox:not([hidden]) div', d => d.map(x => x.textContent));
check('tên mới có nút "+ thêm vào lớp" (chỉ từ đầu tiên)', /Thêm "Hoàng" vào lớp Lop UI 2/.test(sug.at(-1) || ''), sug.join('|'));
await page.click('#acBox div.add');
await page.waitForFunction(() => document.querySelector('#clsList .cls-item.sel .cnt').textContent === '4 HS');
names = await page.$$eval('#cards .card .student', s => s.map(x => x.value));
check('thêm tên vào lớp từ ô gợi ý, mọi card đổi theo', (await page.inputValue('#stuList')).endsWith('Hoàng') && await page.inputValue('#stuInp') === 'Hoàng'
  && names.every(v => v === 'Hoàng'), names.join('|'));
await page.selectOption('#clsSel', '');
await page.fill('#stuInp', '');
await page.click('#stuInp');
await page.keyboard.type('zed');
sug = await page.$$eval('#acBox:not([hidden]) div', d => d.map(x => x.textContent));
check('không chọn lớp: gợi ý tên mọi lớp (kèm tên lớp)', sug.some(s => s === 'ZedLop UI 3') && !sug.some(s => s.includes('Thêm')), sug.join('|'));
check('chọn "Không chọn lớp" sau khi chọn tên từ gợi ý: không bị tự đổi lại', await page.inputValue('#clsSel') === '');
await page.keyboard.press('Escape');
for (const id of [uiCls, 'Lop UI 3']) {
  page.once('dialog', d => d.accept());
  await page.click(`#clsList .cls-item[data-id="${id}"] .del`);
  await page.waitForFunction(id => !document.querySelector(`#clsList .cls-item[data-id="${id}"]`), id);
}
check('xoá lớp', !(await page.$$eval('#clsSel option', o => o.map(x => x.textContent))).some(t => t.startsWith('Lop UI')));

// ---- ảnh không có lỗi: chỉ hiện ảnh + "Không có lỗi", không có nhận xét ----
await page.click('#clear');
const green = Buffer.from(await page.evaluate(() => { const c = document.createElement('canvas'); c.width = 400; c.height = 300;
  const x = c.getContext('2d'); x.fillStyle = '#14c828'; x.fillRect(0, 0, 400, 300); return c.toDataURL('image/png').split(',')[1]; }), 'base64');
await page.setInputFiles('#picker', { name: 'dung-het.png', mimeType: 'image/png', buffer: green });
await page.click('#startBtn');
await page.waitForFunction(() => document.querySelector('#cards .card .no-err'), null, { timeout: 15000 });
const clean = await page.$eval('#cards .card', c => ({ msg: !!c.querySelector('.msg'), corr: c.querySelectorAll('.corr').length,
  copy: !!c.querySelector('.copy-img') && !!c.querySelector('.dl-img'), name: !c.querySelector('.name-opt') || c.querySelector('.name-opt').hidden,
  canvas: c.querySelector('canvas').width, text: c.querySelector('.no-err').textContent }));
check('ảnh không có lỗi: chỉ hiện ảnh + "Không có lỗi", vẫn có Copy/Tải ảnh, không có nhận xét',
  !clean.msg && clean.corr === 0 && clean.copy && clean.name && clean.canvas > 0 && /Không có lỗi/.test(clean.text), JSON.stringify(clean));
{
  const [tab] = await Promise.all([ctx.waitForEvent('page', { timeout: 5000 }), page.click('#cards .card .orig-img')]);
  await tab.waitForLoadState();
  const w = await tab.evaluate(() => document.querySelector('img')?.naturalWidth || 0);
  check('ảnh không có lỗi: nút "Xem ảnh lớn" mở ảnh trong tab mới', /Xem ảnh lớn/.test(await page.textContent('#cards .card .orig-img')) && w > 0, 'rộng ' + w);
  await tab.close();
}

// ---- đáp án dài: xuống dòng, nhỏ chữ, không cắt chữ ----
{
  const LONG = 'My grandmother usually goes to the market near her house every Sunday morning to buy fresh vegetables, fish and some flowers for our family.';
  const WORD = 'pneumonoultramicroscopicsilicovolcanoconiosis'.repeat(4);
  const box = (box_2d, correct, more = {}) => ({ box_2d, wrong: 'x', correct, reason: 'thử', number: '', type: 'box', ...more });
  const cases = {
    'câu dài, khung ở giữa': [box([400, 300, 440, 500], LONG)],
    'câu dài, khung sát mép phải': [box([300, 850, 340, 990], LONG)],
    'câu dài, khung sát góc dưới': [box([950, 10, 995, 200], LONG)],
    'một từ rất dài': [box([400, 100, 440, 300], WORD)],
    'nhiều câu dài sát nhau': [0, 1, 2, 3].map(k => box([200 + k * 60, 100, 240 + k * 60, 900], LONG, { number: String(k + 1) })),
    'câu dài, mũi tên (trắc nghiệm)': [box([500, 400, 540, 480], LONG, { type: 'arrow', number: '6' })],
    'đáp án ngắn': [box([400, 300, 440, 400], "didn't go")],
  };
  let corrections = [];
  await page.route('**/api/grammar', async route => { const r = await route.fetch(); await route.fulfill({ response: r, json: { ...await r.json(), corrections } }); });
  await page.fill('#stuInp', 'Không tên');
  let k = 0;
  for (const [name, list] of Object.entries(cases)) {
    corrections = list;
    await page.click('#clear');
    await page.setInputFiles('#picker', { name: `dai-${++k}.png`, mimeType: 'image/png', buffer: Buffer.concat([await makeImage(false), Buffer.from('dai' + k)]) });
    await page.click('#startBtn');
    await page.waitForFunction(() => document.querySelector('#cards canvas')?.dataset.layout, null, { timeout: 15000 });
    const r = await page.$eval('#cards canvas', c => { const L = JSON.parse(c.dataset.layout), x = c.getContext('2d');
      const sq = s => s.replace(/\s+/g, '');
      const hit = (a, b) => a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3];
      return { L, W: c.width, H: c.height, full: L.every(i => sq(i.lines.join('')) === sq(i.text)),
        inside: L.every(i => { x.font = answerFont(i.fs); return i.rect[0] >= 0 && i.rect[1] >= 0 && i.rect[1] + i.rect[3] <= c.height + 0.5
          && i.lines.every(l => i.rect[0] + x.measureText(l).width <= c.width + 0.5); }),
        margin: L.every(i => i.rect[0] >= 4 && i.rect[0] + i.rect[2] <= c.width - 4),   // không dính sát mép trái / phải
        overlap: L.flatMap((a, i) => L.filter((b, j) => j !== i && (hit(a.rect, b.rect) || hit(a.rect, b.box)))).length }; });
    const info = r.L.map(i => `${i.lines.length} dòng, cỡ ${i.fs}/${i.fs0}${i.arrow ? ', mũi tên' : ''}`).join(' | ');
    fs.writeFileSync(path.join(process.env.SHOT_DIR || tmp, `dai-${k}.png`), Buffer.from((await page.$eval('#cards canvas', c => c.toDataURL('image/png'))).split(',')[1], 'base64'));
    if (name === 'đáp án ngắn') check('đáp án ngắn: vẫn một dòng, giữ nguyên cỡ chữ', r.L[0].lines.length === 1 && r.L[0].fs === r.L[0].fs0 && !r.L[0].arrow, info);
    else check(`${name}: đủ chữ, nằm trọn trong ảnh, không đè nhau`, r.full && r.inside && r.margin && r.overlap === 0 && r.L.every(i => i.lines.length > 1 || i.fs < i.fs0), info);
  }
  await page.unroute('**/api/grammar');
  await page.fill('#cards .corr .fix', LONG);
  const fix = () => page.$eval('#cards .corr .fix', t => ({ v: t.value, h: t.clientHeight, s: t.scrollHeight }));
  const f1 = await fix();
  await page.press('#cards .corr .fix', 'Enter');
  check('ô sửa đáp án: cao theo nội dung, Enter không tạo dòng mới', f1.s <= f1.h + 1 && f1.h > 40 && (await fix()).v === LONG, JSON.stringify(f1));
  check('gõ câu dài vào ô sửa: ảnh vẽ lại, xuống dòng', await page.$eval('#cards canvas', c => JSON.parse(c.dataset.layout)[0].lines.length) > 1);
}

// ---- xoay ảnh bằng tay: xem trước, chấm lại đúng chiều đã chọn ----
{
  await page.click('#clear');
  await page.setInputFiles('#picker', { name: 'xoay.png', mimeType: 'image/png', buffer: Buffer.concat([await makeImage(false), Buffer.from('xoay')]) });
  await page.click('#startBtn');
  const size = () => page.$eval('#cards canvas', c => c.width + 'x' + c.height);
  const drawn = want => page.waitForFunction(w => { const c = document.querySelector('#cards canvas'); return c?.dataset.layout && c.width + 'x' + c.height === w; }, want, { timeout: 15000 });
  await drawn('1000x800');
  const n0 = gradeRequests;
  await page.click('#cards .rot-img');
  const pv = () => page.$eval('#cards .rot-box canvas', c => c.width < c.height);
  const p1 = await pv();
  await page.click('#cards .rot-more'); const p2 = await pv();
  await page.click('#cards .rot-more');
  check('xoay ảnh: xem trước xoay theo từng lần bấm, chưa gửi chấm', p1 && !p2 && await pv() && gradeRequests === n0);
  await page.click('#cards .rot-go');
  await drawn('800x1000');
  check('xoay ảnh: chấm lại đúng 1 lần, ảnh trên card theo chiều mới', gradeRequests === n0 + 1 && await page.$eval('#cards .card', c => c._rotate) === 270, await size());
  await page.click('#cards .retry');
  await page.waitForFunction(() => document.querySelector('#cards .card')._state === 'done');
  await drawn('800x1000');
  await page.click('#cards .rot-img'); await page.click('#cards .rot-go');
  await drawn('1000x800');
  check('"Chấm lại" giữ chiều đã chọn, xoay tiếp thì cộng dồn', await page.$eval('#cards .card', c => c._rotate) === 0, await size());
  await page.click('#cards .rot-img'); await page.click('#cards .rot-cancel');
  check('xoay ảnh: bấm Huỷ thì đóng xem trước', !(await page.$('.rot-box')));
}

// ---- xem ảnh gốc khi chờ chấm / đang chấm ----
{
  await page.click('#clear');
  await page.setInputFiles('#picker', { name: 'xem-goc.png', mimeType: 'image/png', buffer: Buffer.concat([await makeImage(false), Buffer.from('xem-goc')]) });
  const loaded = () => page.waitForFunction(() => { const i = document.querySelector('#cards .src-img img'); return i?.complete && i.naturalWidth === 1000 && i.offsetHeight > 100; }, null, { timeout: 5000 }).then(() => true, () => false);
  check('ảnh gốc hiện ngay khi vừa thả, chưa gửi chấm', await loaded() && await page.$eval('#cards .card', c => c._state) === 'waiting');
  await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'source-image.png') });
  const [tab] = await Promise.all([ctx.waitForEvent('page'), page.click('#cards .src-img')]);
  await tab.waitForLoadState();
  check('bấm ảnh: mở ảnh gốc trong tab mới', tab.url().startsWith('blob:') && await tab.$eval('img', i => i.naturalWidth) === 1000, tab.url());
  await tab.close();
  let release; const gate = new Promise(ok => { release = ok; });
  await page.route('**/api/grammar', async route => { await gate; await route.continue(); });
  await page.click('#startBtn');
  await page.waitForFunction(() => document.querySelector('#cards .card')._state === 'grading');
  check('đang chấm vẫn xem được ảnh gốc', await page.isVisible('#cards .src-img img'));
  release();
  await page.waitForFunction(() => document.querySelector('#cards .card')._state === 'done', null, { timeout: 15000 });
  check('chấm xong: ẩn ảnh xem trước', !(await page.isVisible('#cards .src-img')));
  await page.unroute('**/api/grammar');
  // ảnh trình duyệt không mở được (HEIC): lấy bản JPEG từ server
  const jpg = 'data:image/png;base64,' + (await makeImage(false)).toString('base64');
  await page.route('**/api/preview', route => route.fulfill({ json: { image: jpg } }));
  await page.click('#clear');
  await page.setInputFiles('#picker', { name: 'iphone.heic', mimeType: '', buffer: Buffer.from('heic gia') });
  check('ảnh HEIC: xem trước qua server', await loaded() && await page.$eval('#cards .src-img', b => !b.disabled));
  await page.unroute('**/api/preview');
  await page.setInputFiles('#picker', { name: 'hong.heic', mimeType: '', buffer: Buffer.from('rac') });
  await page.waitForFunction(() => /Không xem trước được/.test(document.querySelector('#cards .src-img')?.textContent), null, { timeout: 5000 });
  check('ảnh hỏng: báo không xem trước được, card vẫn còn', await cards() === 2);
  const url = await page.$eval('#cards .card:last-child', c => c._srcUrl);
  await page.click('#clear');
  check('đóng card: giải phóng ảnh', await page.evaluate(u => fetch(u).then(() => false, () => true), url));
}

// ---- xoay ảnh trước khi chấm ----
{
  await page.click('#clear');
  // chiều gửi lên server mỗi lần chấm, null = app tự nhận ra (Playwright không đọc được form có file nên ghi lại từ fetch của trang)
  await page.evaluate(() => {
    window.sentRot = []; window.fetch0 = window.fetch;
    window.fetch = (u, o) => { if (u === '/api/grammar') sentRot.push(o.body.get('rotate')); return fetch0(u, o); };
  });
  const sent = () => page.evaluate(() => sentRot.splice(0).map(String).join());
  const add = async name => {
    await page.click('#clear');
    await page.setInputFiles('#picker', { name: name + '.png', mimeType: 'image/png', buffer: Buffer.concat([await makeImage(false), Buffer.from(name)]) });
    await page.waitForSelector('#cards .src-rot', { state: 'visible' });
  };
  const seen = (w, h) => page.waitForFunction(([w, h]) => { const i = document.querySelector('#cards .src-img img'); return i.complete && i.naturalWidth === w && i.naturalHeight === h; }, [w, h], { timeout: 5000 }).then(() => true, () => false);
  const finish = () => page.waitForFunction(() => document.querySelector('#cards .card')._state === 'done', null, { timeout: 15000 });
  const size = () => page.$eval('#cards canvas', c => c.width + 'x' + c.height);
  const n0 = gradeRequests;
  await add('xoay-truoc');
  await page.click('#cards .src-rot');
  check('xoay trước khi chấm: ảnh xem trước xoay ngay, chưa gửi chấm', await seen(800, 1000) && gradeRequests === n0);
  await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'rotate-before.png') });
  const [tab] = await Promise.all([ctx.waitForEvent('page'), page.click('#cards .src-img')]);
  await tab.waitForLoadState();
  check('xoay trước khi chấm: tab mới hiện ảnh đã xoay', await tab.$eval('img', i => i.naturalWidth) === 800);
  await tab.close();
  let release; const gate = new Promise(ok => { release = ok; });
  await page.route('**/api/grammar', async route => { await gate; await route.continue(); });
  await page.click('#startBtn');
  await page.waitForFunction(() => document.querySelector('#cards .card')._state === 'grading');
  check('đang chấm: ẩn nút xoay, vẫn thấy ảnh đã xoay', !(await page.isVisible('#cards .src-rot')) && await seen(800, 1000));
  release(); await finish();
  check('xoay trước khi chấm: chấm đúng chiều đã chọn', await sent() === '90' && await size() === '800x1000', await size());
  await page.unroute('**/api/grammar');
  await add('xoay-du-vong');
  for (let i = 0; i < 4; i++) await page.click('#cards .src-rot');
  const full = await seen(1000, 800);
  await page.click('#startBtn'); await finish();
  check('xoay đủ vòng: gửi chiều 0, app không tự xoay nữa', full && await sent() === '0' && await size() === '1000x800', await size());
  await add('khong-xoay');
  await page.click('#startBtn'); await finish();
  check('không bấm xoay: để app tự nhận ra chiều ảnh', await sent() === 'null');
  await add('xoay-khi-loi');
  await page.route('**/api/grammar', route => route.fulfill({ status: 502, contentType: 'application/json', body: JSON.stringify({ detail: 'x', retryable: false }) }));
  await page.click('#startBtn');
  await page.waitForFunction(() => document.querySelector('#cards .card')._state === 'error');
  await page.unroute('**/api/grammar');
  await page.click('#cards .src-rot');
  await page.click('#cards .retry'); await finish();
  check('bài lỗi: xoay rồi "Chấm lại" theo chiều mới', await sent() === 'null,90' && await size() === '800x1000', await size());
  await page.evaluate(() => { window.fetch = fetch0; });
}

// ---- lưu kết quả vào đáp án của lớp ----
await page.evaluate(async () => {
  const j = (m, b) => ({ method: m, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) });
  await fetch('/api/classes', j('POST', { name: 'Lop DA' }));
  await fetch('/api/classes/Lop%20DA', j('PUT', { grammar_answer: '1. cũ' }));
  await loadClasses();
});
await page.click('#clear');
await page.selectOption('#clsSel', '');
await page.fill('#stuInp', 'Không tên');
const bigImage = await makeImage(false);
await page.setInputFiles('#picker', { name: 'dap-an.png', mimeType: 'image/png', buffer: await makeImage(false) });
await page.click('#startBtn');
await page.waitForFunction(() => document.querySelector('#cards .card .save-ans'), null, { timeout: 15000 });
check('chưa chọn lớp: nút lưu đáp án bị mờ', await page.$eval('#cards .save-ans', b => b.disabled));
page.once('dialog', d => d.accept());
await page.selectOption('#clsSel', 'Lop DA');
await page.waitForFunction(() => document.querySelector('#cards .card .save-ans:not([disabled])'), null, { timeout: 15000 });
check('nút ghi rõ tên lớp', /Lưu vào đáp án lớp Lop DA/.test(await page.textContent('#cards .save-ans')));
await page.fill('#cards .corr .fix', 'cô sửa');
await page.click('#cards .save-ans');
await page.waitForSelector('#cards .ans-box:not([hidden])');
const preview = await page.inputValue('#cards .ans-text');
check('xem trước đáp án đầy đủ, có bản sửa của giáo viên và cảnh báo câu không đọc được', /^### /.test(preview) && /1\. cô sửa/.test(preview)
  && /reads/.test(preview) && /Bài 2 câu 3/.test(await page.textContent('#cards .skipped')), preview);
check('xem trước thì chưa lưu', await page.inputValue('#ansGrammar') === '1. cũ');
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'save-answer.png'), fullPage: true });
await page.fill('#cards .ans-text', preview + '\n9. thêm tay');
await page.click('#cards .ans-save');
await page.waitForSelector('#cards .ans-box.saved');
check('lưu: thêm vào cuối đáp án cũ của lớp', await page.inputValue('#ansGrammar') === '1. cũ\n\n' + preview + '\n9. thêm tay', await page.inputValue('#ansGrammar'));
const savedUi = await page.$eval('#cards .card', c => ({ shown: !c.querySelector('.ans-box').hidden, text: c.querySelector('.ans-text').value,
  btns: ['.save-ans', '.ans-save'].map(s => c.querySelector(s)).every(b => b.disabled && /Đã lưu/.test(b.textContent)), dup: c.querySelector('.dup').textContent }));
check('lưu xong: giữ ô đáp án, mờ cả hai nút lưu', savedUi.shown && savedUi.btns && !savedUi.dup && savedUi.text === preview + '\n9. thêm tay', JSON.stringify(savedUi));
await page.click('#cards .retry');
await page.waitForFunction(() => document.querySelector('#cards .card .save-ans:not([disabled])'), null, { timeout: 15000 });
check('chấm lại: xoá ô đáp án, bật lại nút lưu, đáp án đã lưu của lớp giữ nguyên', await page.$eval('#cards .ans-box', b => b.hidden && !b.querySelector('.ans-text').value)
  && /9\. thêm tay/.test(await page.inputValue('#ansGrammar')));
await page.click('#cards .save-ans');
await page.waitForSelector('#cards .ans-box:not([hidden])');
check('lưu lần nữa: cảnh báo trùng tên bài', /trùng/.test(await page.textContent('#cards .dup')));

// ---- tick "Lưu vào đáp án" trước khi chấm ----
const addImage = (name) => page.setInputFiles('#picker', { name, mimeType: 'image/png', buffer: Buffer.concat([bigImage, Buffer.from(name)]) });
let keyRequests = 0;
page.on('request', r => { if (/\/answer-key$/.test(r.url())) keyRequests++; });
await page.click('#clear');
await page.selectOption('#clsSel', '');
await addImage('tick.png'); await addImage('khong-tick.png');
check('chưa chọn lớp: ô tick lưu đáp án bị mờ', await page.$$eval('#cards .want-ans input', b => b.length === 2 && b.every(x => x.disabled)));
await page.selectOption('#clsSel', 'Lop DA');
check('ô tick ghi tên lớp, mặc định tắt', await page.$$eval('#cards .want-ans', l => l.every(x => /Lop DA/.test(x.textContent) && !x.querySelector('input').checked && !x.querySelector('input').disabled)));
await page.check('#cards .card:last-child .want-ans input');
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'want-answer.png') });
const ansBefore = await page.inputValue('#ansGrammar');
await page.click('#startBtn');
await page.waitForSelector('#cards .card:last-child .ans-box:not([hidden])', { timeout: 15000 });
await page.waitForSelector('#cards .card:first-child .save-ans', { timeout: 15000 });
check('đã tick: chấm xong tự mở ô đáp án để xem, chưa lưu; bài không tick thì không gọi AI', keyRequests === 1
  && await page.$eval('#cards .card:first-child .ans-box', b => b.hidden) && await page.inputValue('#ansGrammar') === ansBefore, `${keyRequests} lượt đọc`);

// ---- tiêu đề trang + chấm màu trên icon của tab ----
const tab = async () => await page.$eval('#favicon', e => e.dataset.status) + '|' + await page.title();
const dot = () => page.$eval('#favicon', e => decodeURIComponent(e.href).match(/fill="(#\w+)"/)[1]);
check('icon của tab: chấm xanh dương khi xong', await dot() === '#1d6fe8', await dot());
check('tiêu đề: "Không tên" thì chỉ ghi lớp', await tab() === 'done|Lop DA – Chấm bài tiếng Anh', await tab());
await page.fill('#stuInp', 'Bin');
check('tiêu đề có tên học sinh + lớp', await tab() === 'done|Bin · Lop DA – Chấm bài tiếng Anh', await tab());
await page.fill('#stuInp', '');
check('chưa chọn học sinh: chỉ có trạng thái', await tab() === 'done|Chấm bài tiếng Anh', await tab());
await page.fill('#stuInp', 'Không tên');
await addImage('cho-cham.png');
check('thả thêm bài chưa chấm: bỏ "🔵"', await tab() === '|Lop DA – Chấm bài tiếng Anh', await tab());
await page.click('#clear');
check('xoá hết card: tiêu đề thường', await tab() === '|Lop DA – Chấm bài tiếng Anh', await tab());
// ghi lại mọi lần tiêu đề đổi trạng thái
// âm báo: ghi lại thay vì phát
await page.evaluate(() => { window.sounds = []; window.realPlay = playSound; playSound = k => { sounds.push(k); }; });
const sounds = () => page.evaluate(() => sounds.splice(0).join());
const peak = kind => page.evaluate(async k => {
  const c = new OfflineAudioContext(1, 44100, 44100); scheduleSound(c, k);
  return Math.max(...(await c.startRendering()).getChannelData(0));
}, kind);
check('âm báo có tiếng thật, không vỡ tiếng', await peak('done') > .2 && await peak('done') <= 1 && await peak('error') > .2 && await peak('error') <= 1);
await page.evaluate(() => {
  window.titleLog = [];
  new MutationObserver(() => { const s = document.querySelector('#favicon').dataset.status || '-'; if (titleLog.at(-1) !== s) titleLog.push(s); })
    .observe(document.querySelector('#favicon'), { attributes: true });
});
const titles = () => page.evaluate(() => titleLog.splice(0).join(' > '));
const titleIs = s => page.waitForFunction(s => document.querySelector('#favicon').dataset.status === s, s, { timeout: 20000 });

// ---- tự thử lại khi lỗi: 1, 3, 5 giây rồi dừng ----
const times = []; let failures = Infinity, failBody = { detail: 'AI bận', retryable: true };
await page.route('**/api/grammar', async route => {
  times.push(Date.now());
  if (failures-- > 0) await route.fulfill({ status: 502, contentType: 'application/json', body: JSON.stringify(failBody) });
  else await route.continue();
});
const gradeOne = async name => { await page.click('#clear'); times.length = 0; await addImage(name); await page.click('#startBtn'); };
await gradeOne('loi-mai.png');
await page.waitForSelector('#cards .retry-info');
check('tiêu đề khi chờ tự thử lại: 🟡', /^checking\|/.test(await tab()), await tab());
check('lỗi tạm thời: báo đang tự thử lại lần 1/3', /AI bận[\s\S]*lần 1\/3/.test(await page.textContent('#cards .card .body')));
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'retry.png') });
await page.waitForFunction(() => document.querySelector('#cards .card')._state === 'error', null, { timeout: 20000 });
const gaps = times.slice(1).map((t, i) => (t - times[i]) / 1000);
check('thử lại sau 1, 3, 5 giây rồi dừng, nhắc chấm lại bằng tay', gaps.length === 3 && [1, 3, 5].every((s, i) => gaps[i] >= s - 0.1 && gaps[i] < s + 1.5)
  && /Đã tự thử lại 3 lần/.test(await page.textContent('#cards .card .body')) && /1\/1/.test(await page.textContent('#counter')), gaps.join(', '));
const titlesRetry = await titles();
check('tiêu đề: 🟡 suốt các lần thử lại rồi 🔴', /^(- > )?checking > error$/.test(titlesRetry), titlesRetry);
const s1 = await sounds();
check('âm báo: im lặng khi tự thử lại, lỗi hẳn thì kêu 1 lần', s1 === 'error', s1);
failures = 1; times.length = 0;
await page.click('#cards .retry');
await page.waitForSelector('#cards .retry-now');
await page.click('#cards .retry-now');
await page.waitForSelector('#cards canvas', { timeout: 15000 });
check('chấm lại bằng tay: được thử lại từ đầu, "Thử lại ngay" chấm được', times.length === 2 && /2\/2/.test(await page.textContent('#counter')), await page.textContent('#counter'));
await titleIs('done');
const titlesAgain = await titles();
check('tiêu đề khi chấm lại + thử lại: 🟡 rồi 🔵', titlesAgain === 'checking > done', titlesAgain);
const s2 = await sounds();
check('âm báo: chấm lại xong thì kêu 1 lần', s2 === 'done', s2);
failures = Infinity; failBody = { detail: 'Hết lượt cả ngày', retryable: false };
await gradeOne('het-luot.png');
await page.waitForFunction(() => document.querySelector('#cards .card')._state === 'error');
check('lỗi không tạm thời: không tự thử lại', times.length === 1 && !(await page.$('#cards .retry-now')));
failBody = { detail: 'AI bận', retryable: true };
await gradeOne('dong-card.png');
await page.waitForSelector('#cards .retry-info');
check('đang chờ thử lại: tính là đang bận', await page.evaluate(() => pageBusy()));
await page.click('#cards .remove');
check('đóng card khi chờ thử lại: huỷ, hết bận', await page.evaluate(() => !pageBusy() && done === total));
await page.unroute('**/api/grammar');

// đọc đáp án lỗi tạm thời cũng tự thử lại
let keyFails = 1;
await page.route('**/answer-key', route => keyFails-- > 0
  ? route.fulfill({ status: 502, contentType: 'application/json', body: JSON.stringify(failBody) }) : route.continue());
await gradeOne('doc-dap-an-loi.png');
await page.waitForSelector('#cards .save-ans:not([disabled])', { timeout: 15000 });
await page.click('#cards .save-ans');
await page.waitForFunction(() => /thử lại lần 1\/3/.test(document.querySelector('#cards .save-ans').textContent));
check('tiêu đề khi AI đọc đáp án: 🟡', /^checking\|/.test(await tab()), await tab());
check('đọc đáp án lỗi: tự thử lại, vẫn tính là đang bận', await page.evaluate(() => pageBusy()));
await page.waitForSelector('#cards .ans-box:not([hidden])', { timeout: 15000 });
check('đọc đáp án được sau khi thử lại, hết bận', keyFails < 0 && await page.evaluate(() => !pageBusy()));
await titleIs('done');
await page.unroute('**/answer-key');

// ---- copy tất cả ảnh có lỗi (giả lập chương trình copy-anh/copy_helper.py) ----
const copyBtns = () => page.$$eval('.copy-all', b => b.map(x => x.textContent + (x.disabled ? ' [mờ]' : '')).join('|'));
await page.click('#clear');
check('chưa có ảnh lỗi: hai nút copy tất cả bị mờ', await copyBtns() === '📋 Copy tất cả ảnh có lỗi [mờ]|📋 Copy tất cả ảnh có lỗi [mờ]', await copyBtns());
await page.fill('#stuInp', 'Bin');
for (const n of ['c1.png', 'c2.png', 'c3.png']) await addImage(n);
await page.click('#startBtn');
await page.waitForFunction(() => /\(3 ảnh\)/.test(document.querySelector('.copy-all').textContent), null, { timeout: 15000 });
await titleIs('done');
const s3 = (await sounds()).split(',').at(-1);
check('âm báo: 3 bài xong thì kêu', s3 === 'done', s3);
// bấm cùng lúc: MOCK chấm rất nhanh, bấm lần lượt thì thành 2 lượt riêng
await page.evaluate(() => document.querySelectorAll('#cards .retry').forEach(b => b.click()));
await titleIs('done');
const s4 = await sounds();
check('âm báo: nhiều bài chỉ kêu 1 lần', s4 === 'done', s4);
await page.click('#sndBtn');
check('nút tắt âm báo', /🔕/.test(await page.textContent('#sndBtn')) && await sounds() === '');
await page.click('#cards .card:first-child .retry');
await titleIs('checking'); await titleIs('done');
check('đã tắt thì không kêu', await sounds() === '');
await page.click('#sndBtn');
check('bật lại: kêu thử một tiếng', /🔔/.test(await page.textContent('#sndBtn')) && await sounds() === 'done');
// ---- thông báo của trình duyệt (thay Notification bằng bản ghi lại) ----
await page.evaluate(() => {
  window.notes = []; window.away = true;
  document.hasFocus = () => !away;
  window.Notification = class {
    static permission = 'default';
    static async requestPermission() { return Notification.permission = window.nextPerm; }
    constructor(title, o) { this.title = title; Object.assign(this, o); notes.push(this); }
    close() { this.closed = true; }
  };
  updateNotifyBtn();
});
// lấy các thông báo đã hiện, đóng từng cái để cái đang xếp hàng hiện tiếp
const notes = async () => {
  const all = [];
  for (;;) {
    await page.waitForTimeout(200);
    const got = await page.evaluate(() => notes.splice(0).map(n => { n.onclose?.(); return n.title + ' | ' + n.body; }));
    if (!got.length) return all.join(' // ');
    all.push(...got);
  }
};
const regrade = async () => { await page.evaluate(() => document.querySelectorAll('#cards .retry').forEach(b => b.click())); await titleIs('done'); };
await regrade();
check('thông báo: mặc định tắt', /tắt/.test(await page.textContent('#ntfBtn')) && await notes() === '');
await page.evaluate(() => { nextPerm = 'denied'; });
await page.click('#ntfBtn');
await page.waitForFunction(() => /bị chặn/.test(document.querySelector('#ntfBtn').textContent));
check('thông báo: bị chặn thì chỉ cách mở lại', /Cho phép/.test(await page.textContent('#toast')) && await notes() === '');
await page.evaluate(() => { Notification.permission = 'default'; nextPerm = 'granted'; });
await page.click('#ntfBtn');
await page.waitForFunction(() => /bật/.test(document.querySelector('#ntfBtn').textContent));
check('thông báo: cho phép rồi thì hiện thử', /^Đã bật thông báo/.test(await notes()));
await regrade();
const nt1 = await notes();
check('thông báo: 3 bài chỉ hiện 1 lần, có tên + lớp', nt1 === '✓ Bin · Lop DA: đã chấm xong | 3 bài: 3 ảnh có lỗi', nt1);
await page.evaluate(() => { away = false; });
await regrade();
check('thông báo: đang mở chính tab đó thì không hiện', await notes() === '');
await page.evaluate(() => { away = true; });
await page.route('**/api/grammar', route => route.fulfill({ status: 502, contentType: 'application/json', body: JSON.stringify({ detail: 'x', retryable: false }) }));
await page.click('#cards .card:first-child .retry');
await titleIs('error');
const nt2 = await notes();
check('thông báo: có bài lỗi', nt2 === '⚠ Bin · Lop DA: có bài bị lỗi | 1 bài lỗi', nt2);
await page.unroute('**/api/grammar');
await regrade();
await page.waitForTimeout(200);
const shownNow = () => page.evaluate(() => { const n = notes.at(-1); return n.requireInteraction && !n.closed; });
const early = await shownNow(); await page.waitForTimeout(12500); const late = await shownNow(); await page.waitForTimeout(3500);
check('thông báo: giữ 15 giây rồi tự ẩn', early && late && !(await shownNow()));
await regrade(); await page.waitForTimeout(200);
await page.evaluate(() => { window.gone = notes.at(-1); window.focus = () => { window.focused = true; }; gone.onclick(); });
check('thông báo: bấm vào thì mở tab, đóng thông báo', await page.evaluate(() => focused && gone.closed));
await notes(); await sounds();
await page.evaluate(() => realPlay('done'));
check('phát tiếng thật không lỗi', await page.evaluate(() => audioCtx?.state) === 'running');
check('nút ở đầu và cuối trang ghi đúng số ảnh', await copyBtns() === '📋 Copy tất cả ảnh có lỗi (3 ảnh)|📋 Copy tất cả ảnh có lỗi (3 ảnh)'
  && await page.evaluate(() => { const [a, b] = document.querySelectorAll('.copy-all'); return !!a.closest('#stickyTop') && b.getBoundingClientRect().top > document.querySelector('#history').getBoundingClientRect().top; }));
let sent = null, helperUp = true;
await page.route('http://127.0.0.1:8765/copy', route => {
  if (!helperUp) return route.abort();
  sent = route.request().postDataJSON().images;
  return route.fulfill({ json: { count: sent.length }, headers: { 'Access-Control-Allow-Origin': BASE } });
});
const expected = await page.$$eval('#cards .card canvas', c => c.map(x => x.toDataURL('image/jpeg', 0.95).split(',')[1]).reverse());
await page.click('.copy-all >> nth=1');
await page.waitForFunction(() => /Đã copy 3 ảnh/.test(document.querySelector('#toast').textContent));
check('gửi đủ ảnh đã sửa, bài thả trước đứng trước', sent.length === 3 && sent.every((s, i) => s.data === expected[i] && s.name === 'Bin'));
const pickBtns = () => page.$$eval('.copy-picked', b => b.map(x => x.textContent + (x.disabled ? ' [mờ]' : '')).join('|'));
check('ô Chọn hiện trên ảnh có lỗi, chưa chọn thì nút copy đã chọn mờ', await page.$$eval('#cards .card .pick', p => p.every(x => !x.hidden))
  && await pickBtns() === '☑ Copy ảnh đã chọn [mờ]|☑ Copy ảnh đã chọn [mờ]', await pickBtns());
await page.check('#cards .card:first-child .pick input');
await page.check('#cards .card:last-child .pick input');
check('chọn 2 ảnh: nút ghi đúng số ảnh', await pickBtns() === '☑ Copy ảnh đã chọn (2 ảnh)|☑ Copy ảnh đã chọn (2 ảnh)', await pickBtns());
sent = null;
await page.click('.copy-picked >> nth=1');
await page.waitForFunction(() => /Đã copy 2 ảnh/.test(document.querySelector('#toast').textContent));
check('copy ảnh đã chọn: chỉ gửi ảnh đã tick, bài thả trước đứng trước', sent?.length === 2 && sent[0].data === expected[0] && sent[1].data === expected[2]);
await page.uncheck('#cards .card:last-child .pick input');
for (const b of await page.$$('#cards .card:first-child .corr input[type=checkbox]')) await b.uncheck();
check('ảnh bỏ chọn hết lỗi thì không tính', /\(2 ảnh\)/.test(await copyBtns()), await copyBtns());
check('ảnh hết lỗi: ẩn ô Chọn, không tính vào ảnh đã chọn', await page.$eval('#cards .card:first-child .pick', p => p.hidden) && /\[mờ\]/.test(await pickBtns()), await pickBtns());
await page.$eval('#cards .card:last-child .student', i => { i.value = 'Na'; });   // giả lập 2 tên khác nhau (giao diện không còn sửa tên trên card)
let askedNames = '';
page.once('dialog', d => { askedNames = d.message(); d.dismiss(); });
sent = null;
await page.click('.copy-all >> nth=0');
await page.waitForTimeout(300);
check('nhiều học sinh: hỏi lại, bấm Huỷ thì không copy', /Na, Bin/.test(askedNames) && sent === null, askedNames);
await page.fill('#stuInp', 'Bin');
helperUp = false;
const files = []; const onDownload = d => files.push(d.suggestedFilename());
page.on('download', onDownload);
await page.click('.copy-all >> nth=0');
await page.waitForSelector('#copyHelp[open]');
await page.waitForTimeout(500);
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'copy-help.png') });
check('chưa cài chương trình copy: hiện hộp hướng dẫn + lệnh Linux, không tự tải ảnh', files.length === 0
  && /Chưa cài/.test(await page.textContent('#chTitle')) && await page.textContent('#chCmd') === './copy-anh/install.sh');
check('lệnh cài theo hệ điều hành', await page.evaluate(() => copyInstall('Windows').cmd === 'powershell -ExecutionPolicy Bypass -File copy-anh\\install.ps1'
  && copyInstall('Win32').cmd === copyInstall('Windows').cmd && copyInstall('macOS') === null));
helperUp = true; sent = null;
await page.click('#chRetry');
await page.waitForFunction(() => /Đã copy 2 ảnh/.test(document.querySelector('#toast').textContent));
check('cài xong bấm "Thử lại": copy được, hộp đóng', sent?.length === 2 && !(await page.$('#copyHelp[open]')));
helperUp = false;
await page.click('.copy-all >> nth=0');
await page.waitForSelector('#copyHelp[open]');
await page.click('#chDownload');
await page.waitForTimeout(1500);
page.off('download', onDownload);
check('bấm "Tải ảnh về máy": tải đủ ảnh', files.sort().join() === '01_Bin_da_sua.jpg,02_Bin_da_sua.jpg', files.join());

// ---- ô Chọn trên card phát âm: copy chữ nhận xét ----
const msgBtns = () => page.$$eval('.copy-msgs', b => b.map(x => x.textContent + (x.disabled ? ' [mờ]' : '')).join('|'));
await page.unroute('http://127.0.0.1:8765/copy');
await ctx.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: BASE });
await page.click('#clear');
// WAV im lặng n giây (ffmpeg đọc được)
const wav = n => {
  const size = 16000 * n, b = Buffer.alloc(44 + size);
  b.write('RIFF', 0); b.writeUInt32LE(36 + size, 4); b.write('WAVEfmt ', 8); b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22);
  b.writeUInt32LE(8000, 24); b.writeUInt32LE(16000, 28); b.writeUInt16LE(2, 32); b.writeUInt16LE(16, 34); b.write('data', 36); b.writeUInt32LE(size, 40);
  return b;
};
await page.setInputFiles('#picker', [1, 2].map(n => ({ name: `v${n}.wav`, mimeType: 'audio/wav', buffer: wav(n) })));
await addImage('chung.png');
await page.click('#startBtn');
await page.waitForFunction(() => [...document.querySelectorAll('#cards .card')].filter(c => c._state === 'done').length === 3, null, { timeout: 15000 });
await page.fill('#cards .card:last-child .msg', 'Nhận xét một');   // bài thả trước nằm dưới
await page.fill('#cards .card:nth-child(2) .msg', 'Nhận xét hai');
check('phát âm: có ô Chọn, mặc định tắt, nút copy nhận xét mờ', await page.$$eval('#cards .card .pick', p => p.every(x => !x.hidden && !x.querySelector('input').checked))
  && await msgBtns() === '☑ Copy nhận xét đã chọn [mờ]|☑ Copy nhận xét đã chọn [mờ]', await msgBtns());
check('nút copy ảnh không tính bài phát âm', /\(1 ảnh\)/.test(await copyBtns()), await copyBtns());
for (const c of await page.$$('#cards .card .pick input')) await c.check();
check('tick cả ảnh lẫn phát âm: mỗi nút đếm riêng', /\(2 bài\)/.test(await msgBtns()) && /\(1 ảnh\)/.test(await pickBtns()), await msgBtns() + await pickBtns());
await page.click('.copy-msgs >> nth=0');
await page.waitForFunction(() => /Đã copy 2 nhận xét/.test(document.querySelector('#toast').textContent));
check('copy nhận xét đã chọn: dạng chữ, bài thả trước đứng trước', await page.evaluate(() => navigator.clipboard.readText()) === 'Nhận xét một\n\nNhận xét hai');
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'copy-chung.png') });
await page.fill('#cards .card:last-child .msg', '');
check('xoá hết nhận xét: ẩn ô Chọn, không tính', await page.$eval('#cards .card:last-child .pick', p => p.hidden) && /\(1 bài\)/.test(await msgBtns()), await msgBtns());
const bar = await page.$eval('.toolbar', t => ({ over: t.scrollWidth - t.clientWidth, h: t.offsetHeight }));
check('thanh nút không tràn ngang, không bị kéo cao', bar.over <= 0 && bar.h < 130, JSON.stringify(bar));
await sounds(); await notes();   // bỏ âm báo, thông báo của đoạn trên
await page.evaluate(() => window.scrollTo(0, 0));
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'copy-all.png') });
await page.fill('#stuInp', 'Không tên');

// ---- tiêu đề theo thư mục theo dõi (giả lập /api/inbox) ----
const resultId = await page.$eval('#cards .card', c => c._resultId);
await page.click('#clear');
let ibItems = [];
await page.route('**/api/inbox', route => {
  const counts = {}; ibItems.forEach(i => { counts[i.status] = (counts[i.status] || 0) + 1; });
  return route.fulfill({ json: { running: true, stop_at: null, dir: 'x', max_age_days: 3, counts, items: ibItems } });
});
await page.route('**/api/inbox/*/done', route => { ibItems = []; return route.fulfill({ json: { ok: true } }); });
const ibItem = (status, updated_at, more = {}) => ({ id: 9001, path: 'Lop DA/a.png', class_name: 'Lop DA', class_known: true, error: '', result_id: resultId, status, updated_at, ...more });
const pollAs = async (...items) => { ibItems = items; await page.evaluate(() => pollInbox()); return tab(); };
check('thư mục: bài đang chờ -> 🟡', /^checking\|/.test(await pollAs(ibItem('pending', 't1'))), await tab());
check('thư mục: bài lỗi -> 🔴', /^error\|/.test(await pollAs(ibItem('error', 't2', { error: 'hỏng' }))), await tab());
check('thư mục: đang chấm -> 🟡', /^checking\|/.test(await pollAs(ibItem('grading', 't3'))), await tab());
check('thư mục: chấm xong -> 🔵', /^done\|/.test(await pollAs(ibItem('graded', 't4'))), await tab());
const s5 = await sounds();
const nt3 = await notes();
check('thông báo thư mục: lỗi rồi xong', nt3 === '⚠ Thư mục theo dõi: có bài bị lỗi | 1 bài lỗi // ✓ Thư mục theo dõi: đã chấm xong | Xong 1 bài', nt3);
check('âm báo thư mục: lỗi rồi xong', s5 === 'error,done', s5);
await page.click('#ibCards .done-btn');
await page.waitForFunction(() => !document.querySelector('#ibCards .card'));
check('thư mục: bấm "✓ Xong" hết card -> tiêu đề thường', !/^\w+\|/.test(await tab()), await tab());
await pollAs(ibItem('graded', 't4b', { id: 9002 }));
const s6 = await sounds();
check('âm báo thư mục: bài xong giữa 2 lần hỏi vẫn kêu', s6 === 'done', s6);
await pollAs(ibItem('graded', 't4b', { id: 9002 }));
check('âm báo thư mục: bài đã báo thì không kêu lại', await sounds() === '');
await notes();
await pollAs(ibItem('graded', 't4b', { id: 9002 }));
check('thông báo thư mục: bài đã báo thì không hiện lại', await notes() === '');
await pollAs();
await page.evaluate(() => { ibBefore = null; });
check('thư mục: bài đã xong từ trước khi mở trang không tính', !/^\w+\|/.test(await pollAs(ibItem('graded', 't5'))) && !!(await page.$('#ibCards .card')), await tab());
await pollAs();
await page.unroute('**/api/inbox'); await page.unroute('**/api/inbox/*/done');
await page.evaluate(() => pollInbox());

// ---- hỏi lại khi tải lại trang ----
const tryReload = async () => {
  let type = '';
  const onDialog = d => { type = d.type(); d.dismiss(); };
  page.on('dialog', onDialog);
  await page.reload({ timeout: 5000 }).catch(() => {});   // bấm "Ở lại" thì lệnh tải lại bị huỷ
  page.off('dialog', onDialog);
  return type;
};
await page.click('#clear');
await addImage('giu-lai.png');
check('còn bài chờ chấm: hỏi lại khi tải lại trang, giữ nguyên bài', await tryReload() === 'beforeunload' && await cards() === 1);
await page.click('#clear');
check('không còn bài nào: tải lại không hỏi', await tryReload() === '');
await page.waitForFunction(() => classes.length > 0);
// còn dữ liệu chưa đồng bộ lên Google Drive (giả lập /api/sync)
let sync = { state: 'pending', unsynced: true, error: '', last_ok: null, answers_rev: 0, stats_rev: 0, clock_skew: 0 };
await page.route('**/api/sync', route => { if (route.request().method() === 'POST') sync = { ...sync, state: 'ok', unsynced: false }; return route.fulfill({ json: sync }); });
await page.evaluate(() => loadSync());
await page.click('#sndBtn'); await page.click('#sndBtn');   // Chrome chỉ hỏi khi đã thao tác trên trang
check('chưa đồng bộ: hỏi lại khi đóng trang, nút nhắc đồng bộ', await tryReload() === 'beforeunload' && /Chưa đồng bộ/.test(await page.textContent('#syncChip')));
await page.waitForFunction(() => /chưa đồng bộ/.test(document.querySelector('#toast').textContent));
await page.click('#syncChip');
await page.waitForFunction(() => /Đã đồng bộ/.test(document.querySelector('#syncChip').textContent));
check('bấm đồng bộ xong: đóng trang không hỏi', await tryReload() === '');
await page.unroute('**/api/sync');
await page.reload();
await page.waitForFunction(() => classes.length > 0);

// ---- tab Offline / Online ----
await page.request.post(BASE + '/api/classes', { data: { name: 'Lop DA' } });   // có sẵn rồi thì thôi
await page.request.put(BASE + '/api/classes/Lop%20DA', { data: { students: 'Offa' } });
await page.reload();
await page.waitForFunction(() => classes.length > 0);
const tabOn = () => page.$eval('#tabs .on', b => b.dataset.mode);
const clsNames = () => page.$$eval('#clsSel option', o => o.map(x => x.value).filter(Boolean));
check('mở trang: tab Offline', await tabOn() === 'offline' && (await clsNames()).includes('Lop DA'));
await page.selectOption('#clsSel', 'Lop DA');
await page.click('#tabs [data-mode=online]');
check('tab Online: chưa có lớp, không lẫn lớp offline', await tabOn() === 'online' && (await clsNames()).length === 0);
if (await page.$eval('#clsPanel', p => p.hidden)) await page.click('#clsMgrToggle');
await page.fill('#clsNew', 'Lop DA'); await page.press('#clsNew', 'Enter');
await page.waitForFunction(() => classes.length === 1);
check('tab Online: thêm lớp trùng tên lớp offline, hiện tên ngắn, học sinh riêng', (await clsNames()).join() === 'Lop DA (online)'
  && await page.textContent('#clsList .nm') === 'Lop DA' && await page.$eval('#clsSel', s => s.options[1].textContent) === 'Lop DA' && await page.inputValue('#stuList') === '');
await page.fill('#clsNew', 'lop da'); await page.press('#clsNew', 'Enter');
await page.waitForSelector('#clsErr:not([hidden])');
check('trùng tên trong cùng tab: báo lỗi dưới ô nhập, gõ lại thì ẩn', /đã có ở tab Online/.test(await page.textContent('#clsErr')));
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'trung-ten.png') });
await page.type('#clsNew', 'x');
check('gõ lại: ẩn lỗi', await page.$eval('#clsErr', e => e.hidden));
page.once('dialog', d => d.accept());
await page.click('#clsList .del');
await page.waitForFunction(() => classes.length === 0);
await page.fill('#clsNew', 'On UI'); await page.press('#clsNew', 'Enter');
await page.waitForFunction(() => classes.some(c => c.name === 'On UI'));
await page.fill('#stuList', 'Ona\nOnb'); await page.click('#stuSave');
await page.waitForFunction(() => /2 HS/.test(document.querySelector('#clsSumBar').textContent));
await page.click('#clsClose');
await page.click('#stuInp');
const onSug = await page.$$eval('#acBox div', d => d.map(x => x.textContent));
check('tab Online: chỉ gợi ý học sinh online', onSug.some(t => /Ona/.test(t)) && !onSug.some(t => /Offa/.test(t)), onSug.join('|'));
await page.click('#acBox div:has-text("Ona")');
check('chọn học sinh online thì tự chọn lớp online, tiêu đề ghi online', await page.inputValue('#clsSel') === 'On UI' && /\(online\)/.test(await page.title()), await page.title());
await addImage('online.png');
await page.click('#startBtn');
await page.waitForFunction(() => document.querySelector('#cards .card')?._state === 'done', null, { timeout: 15000 });
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'online.png') });
await page.click('#clear');
await page.setInputFiles('#picker', { name: 'ngan.wav', mimeType: 'audio/wav', buffer: wav(3) });
check('tab Online: video chấm kiểu video ngắn', await page.textContent('#cards .card .tag') === 'Phát âm');
await page.click('#clear');
await page.click('#tabs [data-mode=lesson]');
check('tab Buổi học: dùng chung lớp với tab Online, giữ lớp + học sinh đang chọn', await tabOn() === 'lesson' && (await clsNames()).join() === 'On UI'
  && await page.inputValue('#clsSel') === 'On UI' && await page.inputValue('#stuInp') === 'Ona' && /\(buổi học\)/.test(await page.title()), await page.title());
await page.setInputFiles('#picker', { name: 'buoi-hoc.wav', mimeType: 'audio/wav', buffer: wav(5) });
await page.click('#startBtn');
await page.waitForSelector('#cards .card .issues', { timeout: 15000 });
check('tab Buổi học: video chấm kiểu buổi học, có mốc thời gian', await page.textContent('#cards .card .tag.k-lesson') === 'Buổi học online'
  && (await page.$$eval('#cards .ts', b => b.map(x => x.textContent))).join() === '▶ 00:01' && !(await page.inputValue('#cards .msg')).includes('00:01'));
await page.click('#cards .ts');
await page.waitForFunction(() => { const a = document.querySelector('#cards audio'); return !a.paused || a.currentTime > 0; });
check('buổi học: có ô Chọn để copy nhận xét', await page.$eval('#cards .card .pick', p => !p.hidden));
await page.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'lesson.png') });
page.once('dialog', d => d.dismiss());
await page.click('#tabs [data-mode=offline]');
check('đổi tab khi còn bài: hỏi, bấm Huỷ thì giữ nguyên', await tabOn() === 'lesson' && await cards() === 1);
page.once('dialog', d => d.accept());
await page.click('#tabs [data-mode=offline]');
check('đổi tab: xoá bài trên màn hình, về lại lớp offline đã chọn, tên để trống', await tabOn() === 'offline' && await cards() === 0
  && await page.inputValue('#clsSel') === 'Lop DA' && await page.inputValue('#stuInp') === '');
await page.evaluate(() => { document.querySelector('#history').open = true; });
await page.selectOption('#hGroup', 'online');
await page.waitForFunction(() => { const r = [...document.querySelectorAll('#hBody tr[data-id]')]; return r.length === 2 && r.every(x => /On UI/.test(x.textContent)); });
check('lịch sử lọc Online: chỉ bài và lớp online', (await page.$$eval('#hClass option', o => o.map(x => x.textContent))).join('|') === 'Tất cả lớp|On UI');
await page.click('#tabs [data-mode=lesson]');
check('từ Offline sang Buổi học: nhớ lớp online đã chọn', await page.inputValue('#clsSel') === 'On UI');
await page.click('#tabs [data-mode=offline]');
await page.click('#hBody tr:last-child .h-open');
await page.waitForSelector('#cards .card canvas');
check('mở bài online từ tab Offline: card vẫn ghi lớp online', await page.$eval('#cards .card .card-cls', s => s.selectedOptions[0].textContent) === 'On UI');
await page.click('#clear');
await page.selectOption('#hGroup', '');
await page.evaluate(() => { document.querySelector('#history').open = false; });
await page.click('#tabs [data-mode=online]');
await page.waitForTimeout(300);
await page.reload();
await page.waitForFunction(() => classes.length > 0);
check('tải lại trang khi đang ở tab Online: vẫn ở Online, giữ lớp online', await tabOn() === 'online' && await page.inputValue('#clsSel') === 'On UI'
  && await page.textContent('#clsLbl') === 'Lớp online:');
await page.click('#tabs [data-mode=lesson]');
const p2 = await ctx.newPage();
p2.on('pageerror', e => errors.push('tab moi: ' + e.message));
await p2.goto(BASE);
await p2.waitForFunction(() => classes.length > 0);
check('mở tab Chrome mới: vào tab chọn gần nhất (Buổi học online)', await p2.$eval('#tabs .on', b => b.dataset.mode) === 'lesson'
  && /Video buổi học/.test(await p2.textContent('#dropVideo')) && await p2.inputValue('#clsSel') === 'On UI');
await p2.close();
await page.click('#tabs [data-mode=offline]');
await page.reload();
await page.waitForFunction(() => classes.length > 0);
check('về Offline rồi tải lại: ở Offline, đúng lớp offline', await tabOn() === 'offline' && await page.inputValue('#clsSel') === 'Lop DA');

// ---- trang thống kê: theo lớp, học sinh, tháng, VND + USD ----
await page.request.put(BASE + '/api/prices/mock', { data: { provider: 'gemini', input_per_m: 1.5, output_per_m: 9 } });
await page.evaluate(() => loadDayCost());
const dayCost = await page.textContent('#dayCost');
check('header: tổng tiền hôm nay cạnh nút Thống kê', /^Hôm nay: 0 đ\*? \/ nếu trả phí hết: [\d.]+ đ/.test(dayCost) && !/hết: 0 đ/.test(dayCost), dayCost);
await page.evaluate(() => { document.querySelector('#history').open = true; });
await page.waitForSelector('#hBody .h-open');
await page.click('#hBody .h-open');
await page.waitForSelector('#cards .card .cost');
const cost = await page.textContent('#cards .card .cost');
check('card: có giá ước tính', /^0 đ \(nếu trả phí: [\d.]+ đ\)$/.test(cost), cost);
if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT });
await page.click('#clear');
const sp = await ctx.newPage();
sp.on('pageerror', e => errors.push('thong-ke: ' + e.message));
await sp.goto(BASE + '/thong-ke.html');
await sp.waitForSelector('#classes tr.cls');
check('thống kê: tiền hiện cả VND và USD', /đ.*USD/s.test(await sp.textContent('#classes tr.total')));
await sp.click('#classes tr.cls[data-id="Lop DA"]');
const stu = await sp.$$eval('#classes tr.stu td:first-child', t => t.map(x => x.textContent));
check('thống kê: mở lớp thấy học sinh và dòng lưu đáp án', stu.includes('Không tên') && stu.some(t => /Lưu đáp án/.test(t)), stu.join('|'));
await sp.click('#classes th[data-sort="calls"]');
const callsCol = await sp.$$eval('#classes tr.cls td:nth-child(3)', t => t.map(x => +x.textContent.replace(/\D/g, '')));
check('thống kê: sắp xếp theo cột', callsCol.every((v, i) => !i || v <= callsCol[i - 1]), callsCol.join('|'));
await sp.click('#months tbody tr[data-month]');
await sp.waitForFunction(() => /Tháng/.test(document.querySelector('#periodLbl').textContent));
check('thống kê: bấm một tháng thì xem chi tiết tháng đó', /^\d{4}-\d{2}$/.test(await sp.inputValue('#days')) && !!(await sp.$('#months tr.sel')) && !!(await sp.$('#classes tr.cls')));
await sp.selectOption('#group', 'online');
await sp.waitForFunction(() => { const r = [...document.querySelectorAll('#classes tr.cls')]; return r.length === 1 && r[0].dataset.id === 'On UI'; });
check('thống kê: lọc Online chỉ còn lớp online', /💻/.test(await sp.textContent('#classes tr.cls')));
await sp.selectOption('#group', '');
await sp.screenshot({ path: path.join(process.env.SHOT_DIR || tmp, 'stats.png'), fullPage: true });
await sp.close();

// ---- đang chấm: bước, model, đồng hồ, màu cam khi chờ lâu ----
let prog = { n: 1, step: 'queue', model: '', paid: false, note: '', seconds: 3 }, jobId = '', letGo;
const held = new Promise(ok => { letGo = ok; });
await page.route('**/api/progress*', r => r.fulfill({ json: { [new URL(r.request().url()).searchParams.get('ids')]: prog } }));
await page.route('**/api/grammar', async r => { jobId = r.request().headers()['x-job-id']; await held; await r.continue(); });
await page.fill('#stuInp', 'Không tên');
await drop(...await center('#drop'), [mk('Tien-do.png')]);
await page.click('#startBtn');
const pg = re => page.waitForFunction(s => new RegExp(s).test(document.querySelector('#cards .pg')?.textContent), re, { timeout: 6000 }).then(() => true, () => false);
check('đang chấm: hiện chờ đến lượt', await pg('Chờ đến lượt.*\\d+ giây') && !!jobId, await page.textContent('#cards .pg'));
prog = { n: 2, step: 'ai', model: 'gemini-x', paid: true, note: 'gemini-y trả lời quá chậm, đã đổi model', seconds: 12 };
check('đang chấm: hiện model đang chờ, giây, ghi chú', await pg('đang chờ gemini-x \\(trả phí\\) trả lời… 1[2-9] giây.*⚠ gemini-y trả lời quá chậm'), await page.textContent('#cards .pg'));
const slow = () => page.$eval('#cards .pg', el => el.classList.contains('slow'));
const before60 = await slow();
await page.evaluate(() => { tracked.forEach(j => { j.t0 -= 65000; }); });
check('đang chấm: quá 60 giây chuyển màu cam, có tổng thời gian', !before60 && await pg('\\(tổng 1 phút \\d\\d giây\\)') && await slow(), await page.textContent('#cards .pg'));
letGo();
await page.waitForSelector('#cards .card .dur');
check('chấm xong: ghi thời gian chấm, dừng đồng hồ', /chấm trong \d+ giây/.test(await page.textContent('#cards .card .dur')) && await page.evaluate(() => tracked.size) === 0, await page.textContent('#cards .card .dur'));
await page.unroute('**/api/progress*'); await page.unroute('**/api/grammar');

// ---- trang Log AI: cuộn tải thêm, request đang chờ, log mới chèn trên cùng, lọc, xem lỗi ----
const lp = await ctx.newPage();
lp.on('pageerror', e => errors.push('log-ai: ' + e.message));
const mkLog = (id, x = {}) => ({ id, started_at: '2026-12-29T10:00:00Z', provider: 'gemini', model: 'm1', paid: false, source: '', kind: 'grammar', class_name: 'k5',
  student: 'Bin', filename: id + '.jpg', status: 'ok', error: '', ms: 4200, input_tokens: 10, output_tokens: 5, thinking_tokens: 5, vnd: 3, ...x });
let logTop = 120, logRun = [mkLog(121, { status: 'running', ms: 65000, input_tokens: null })];
await lp.route('**/api/logs?*', r => {
  const s = new URL(r.request().url()).searchParams, before = +s.get('before'), all = [];
  for (let i = logTop; i > 0; i--) all.push(mkLog(i, i % 10 ? {} : { status: 'timeout', error: 'loi <b>' + i, input_tokens: null }));
  const hit = all.filter(x => (!before || x.id < before) && (s.get('status') !== 'fail' || x.status !== 'ok')), rows = hit.slice(0, 50);
  r.fulfill({ json: { rows, running: before ? [] : logRun, next: hit.length > 50 ? rows.at(-1).id : null, models: ['m1'], days: 30 } });
});
await lp.goto(BASE + '/log-ai.html');
const nLog = () => lp.$$eval('#rows tr', t => t.length);
await lp.waitForFunction(() => document.querySelectorAll('#rows tr').length >= 50);
check('log AI: trang đầu 50 dòng, request đang chờ ở trên cùng', await nLog() === 50 && /Đang chờ trả lời.*1 phút 0\d giây/s.test(await lp.textContent('#running')), await nLog() + '');
logRun = []; logTop = 122;
await lp.waitForFunction(() => document.querySelectorAll('#rows tr').length === 52, null, { timeout: 6000 }).catch(() => {});
check('log AI: xong thì chuyển xuống danh sách, đúng thứ tự', await nLog() === 52 && !(await lp.$('#running tr')) && await lp.$eval('#rows tr', t => t.dataset.id) === '122');
for (let i = 0; i < 6 && !/hết log/.test(await lp.textContent('#more')); i++) { await lp.evaluate(() => window.scrollTo(0, document.body.scrollHeight)); await lp.waitForTimeout(400); }
const logIds = await lp.$$eval('#rows tr', t => t.map(x => +x.dataset.id));
check('log AI: cuộn xuống tự tải hết, không trùng, không sót', logIds.length === 122 && logIds.every((v, i) => v === 122 - i), logIds.length + '');
await lp.selectOption('#status', 'fail');
await lp.waitForFunction(() => document.querySelectorAll('#rows tr').length === 12);
await lp.click('#rows summary');
check('log AI: lọc lỗi, bấm xem nội dung lỗi', await lp.$eval('#rows details[open] pre', p => p.textContent) === 'loi <b>120');
await lp.waitForTimeout(2500);
check('log AI: tự cập nhật không đóng lỗi đang xem', !!(await lp.$('#rows details[open]')));
await lp.unroute('**/api/logs?*');
await lp.selectOption('#status', '');
await lp.waitForSelector('#rows tr');
check('log AI: dữ liệu thật của server', /mock/.test(await lp.textContent('#rows tr')), (await lp.textContent('#rows tr')).replace(/\s+/g, ' '));
await lp.close();

await page.evaluate(() => window.scrollTo(0, 0));
await drop(...await center('#drop'), [mk('Z.png')]);
const firstCardTop = await page.$eval('#cards .card', el => el.getBoundingClientRect().top);
check('card mới nằm trong màn hình sau khi thả', firstCardTop >= 0 && firstCardTop < 800, 'top=' + Math.round(firstCardTop));
check('không có lỗi JS', errors.length === 0, errors.join('; '));

await browser.close();
fs.rmSync(tmp, { recursive: true, force: true });
console.log(failed ? `${failed} test lỗi` : 'Tất cả test kéo thả đều qua');
process.exit(failed ? 1 : 0);
