#!/usr/bin/env node
// ui-check: screenshots at phone/tablet/desktop + axe-core accessibility + console/network errors.
// Usage: node ui_check.cjs <url> [--storage-state state.json] [--wait ms] [--out dir]
// Exit code 1 when axe reports critical violations or the page fails to load.
const { execSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const DEPS = process.env.DEVFLOW_DEPS || path.join(os.homedir(), '.cache', 'devflow', 'node');
const STATE = path.join(os.tmpdir(), 'devflow');

function deps() {
  const mod = (m) => path.join(DEPS, 'node_modules', m);
  if (!fs.existsSync(mod('playwright')) || !fs.existsSync(mod('axe-core'))) {
    fs.mkdirSync(DEPS, { recursive: true });
    execSync(`npm i --silent --no-audit --no-fund --prefix "${DEPS}" playwright axe-core`, { stdio: 'inherit' });
  }
  // Idempotent: downloads chromium only when this playwright version lacks it.
  execSync(`"${mod('.bin/playwright')}" install chromium`, { stdio: 'ignore' });
  return { chromium: require(mod('playwright')).chromium, axeSource: fs.readFileSync(require.resolve(mod('axe-core/axe.min.js')), 'utf8') };
}

function args() {
  const a = process.argv.slice(2);
  const opt = { url: null, storageState: undefined, wait: 1500, out: path.join(STATE, 'ui', new Date().toISOString().replace(/[:.]/g, '-')) };
  for (let i = 0; i < a.length; i++) {
    if (a[i] === '--storage-state') opt.storageState = a[++i];
    else if (a[i] === '--wait') opt.wait = Number(a[++i]);
    else if (a[i] === '--out') opt.out = a[++i];
    else opt.url = a[i];
  }
  if (!opt.url) { console.error('usage: node ui_check.cjs <url> [--storage-state f] [--wait ms] [--out dir]'); process.exit(2); }
  return opt;
}

const VIEWPORTS = [['phone', 390, 844], ['tablet', 820, 1180], ['desktop', 1440, 900]];

(async () => {
  const opt = args();
  const { chromium, axeSource } = deps();
  fs.mkdirSync(opt.out, { recursive: true });
  const browser = await chromium.launch();
  let critical = 0;
  let failed = false;
  for (const [name, width, height] of VIEWPORTS) {
    const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1, storageState: opt.storageState });
    const page = await ctx.newPage();
    const errors = [];
    page.on('console', (m) => m.type() === 'error' && errors.push(`console: ${m.text()}`));
    page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
    page.on('requestfailed', (r) => errors.push(`requestfailed: ${r.url()} ${r.failure()?.errorText}`));
    page.on('response', (r) => r.status() >= 400 && errors.push(`http ${r.status()}: ${r.url()}`));
    try {
      await page.goto(opt.url, { waitUntil: 'networkidle', timeout: 30000 });
    } catch (e) {
      failed = true;
      errors.push(`goto: ${e.message.split('\n')[0]}`);
    }
    await page.waitForTimeout(opt.wait);
    const shot = path.join(opt.out, `${name}.png`);
    await page.screenshot({ path: shot, fullPage: true });
    // Horizontal overflow is the most common mobile layout bug and invisible in a cropped screenshot.
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    await page.addScriptTag({ content: axeSource });
    const axe = await page.evaluate(async () => (await window.axe.run(document, { resultTypes: ['violations'] })).violations);
    const serious = axe.filter((v) => v.impact === 'critical' || v.impact === 'serious');
    critical += axe.filter((v) => v.impact === 'critical').length;
    console.log(`\n## ${name} ${width}x${height} -> ${shot}`);
    if (overflow > 0) console.log(`- LAYOUT: horizontal overflow of ${overflow}px`);
    for (const v of serious) {
      console.log(`- AXE ${v.impact}: ${v.id} — ${v.help} (${v.nodes.length} nodes) e.g. ${v.nodes[0]?.target?.join(' ')}`);
    }
    for (const e of [...new Set(errors)].slice(0, 15)) console.log(`- ${e}`);
    if (!serious.length && !errors.length && overflow <= 0) console.log('- no axe serious/critical, no errors, no overflow');
    await ctx.close();
  }
  await browser.close();
  fs.mkdirSync(STATE, { recursive: true });
  fs.writeFileSync(path.join(STATE, 'ui-check.stamp'), `${opt.url}\n${opt.out}\n`);
  console.log(`\nScreenshots in ${opt.out}. Now READ each PNG and report what you see.`);
  process.exit(critical || failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
