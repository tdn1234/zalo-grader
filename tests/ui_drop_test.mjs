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

await page.waitForFunction(() => document.querySelector('#cards .card .msg'), null, { timeout: 15000 });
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
await drop(640, 300, [], { items: [{ mimeType: 'text/uri-list', data: 'https://example.com/a.jpg' }] });
const t2 = await page.textContent('#toast');
check('kéo link (không có file) có thông báo', await cards() === n && /Không nhận được file/.test(t2), t2);

const firstCardTop = await page.$eval('#cards .card', el => el.getBoundingClientRect().top);
check('card mới nằm trong màn hình sau khi thả', firstCardTop >= 0 && firstCardTop < 800, 'top=' + Math.round(firstCardTop));
check('không có lỗi JS', errors.length === 0, errors.join('; '));

await browser.close();
fs.rmSync(tmp, { recursive: true, force: true });
console.log(failed ? `${failed} test lỗi` : 'Tất cả test kéo thả đều qua');
process.exit(failed ? 1 : 0);
