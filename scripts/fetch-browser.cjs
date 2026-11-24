/**
 * 下载并内置 Google Chrome for Testing（真实 Chrome 二进制，可随产品分发）。
 *
 * 为什么是 Chrome for Testing：
 *   - 它是官方 Chrome 构建，ProductName / UA / Sec-CH-UA 品牌串、专有编解码、CDM 都与正式版一致，
 *     不像纯 Chromium 那样在指纹上露馅；
 *   - 允许自动化场景分发（正式版 Chrome 安装包不允许再分发）；
 *   - 版本固定，不会被用户环境里的自动更新打乱。
 *
 * 用法：
 *   node scripts/fetch-browser.cjs                  # 已存在同版本则跳过
 *   node scripts/fetch-browser.cjs --force          # 强制重新下载
 *   node scripts/fetch-browser.cjs --channel=beta   # 指定 channel（stable/beta/dev/canary）
 *   node scripts/fetch-browser.cjs --platform=win64 # 指定平台（默认按当前 OS）
 *
 * 产物：backend/browsers/chrome-<platform>/ + VERSION + CHROME_INFO.txt
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const extract = require('extract-zip');

const META_URL =
  'https://googlechromelabs.github.io/chrome-for-testing/last-known-good-versions-with-downloads.json';
const ROOT = path.join(__dirname, '..', 'backend', 'browsers');

// 内置内核落后本机正式版超过该数量（大版本）就告警
const LAG_WARN_MAJOR = 3;

function argValue(name, fallback) {
  const hit = process.argv.slice(2).find((a) => a.startsWith(`--${name}=`));
  return hit ? hit.split('=').slice(1).join('=') : fallback;
}

function defaultPlatform() {
  if (process.platform === 'win32') return 'win64';
  if (process.platform === 'darwin') return process.arch === 'arm64' ? 'mac-arm64' : 'mac-x64';
  return 'linux64';
}

function channelLabel(key) {
  return key.charAt(0).toUpperCase() + key.slice(1);
}

/** 读本机已安装 Chrome 的大版本：安装目录下有 `157.0.8103.79` 这样的版本文件夹 */
function installedChromeVersion() {
  if (process.platform !== 'win32') return '';
  const bases = [
    path.join(process.env.ProgramFiles || 'C:\\Program Files', 'Google', 'Chrome', 'Application'),
    path.join(process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)', 'Google', 'Chrome', 'Application'),
    path.join(process.env.LOCALAPPDATA || '', 'Google', 'Chrome', 'Application'),
  ];
  let best = '';
  for (const base of bases) {
    try {
      for (const name of fs.readdirSync(base)) {
        if (/^\d+\.\d+\.\d+\.\d+$/.test(name)) {
          if (!best || compareVersion(name, best) > 0) best = name;
        }
      }
    } catch (_) {
      /* 目录不存在，忽略 */
    }
  }
  return best;
}

function compareVersion(a, b) {
  const na = a.split('.').map(Number);
  const nb = b.split('.').map(Number);
  for (let i = 0; i < Math.max(na.length, nb.length); i++) {
    const x = na[i] || 0;
    const y = nb[i] || 0;
    if (x !== y) return x > y ? 1 : -1;
  }
  return 0;
}

async function download(url, dst) {
  const res = await fetch(url, { redirect: 'follow' });
  if (!res.ok) throw new Error(`下载失败 ${res.status} ${url}`);
  const total = Number(res.headers.get('content-length') || 0);
  const buf = Buffer.from(await res.arrayBuffer());
  fs.writeFileSync(dst, buf);
  return { bytes: buf.length, total };
}

/** 精简体积：locales 只留中英文，去掉安装器存根 */
function trimTree(platform, dir) {
  const localesDir = path.join(dir, 'locales');
  if (fs.existsSync(localesDir)) {
    const keep = new Set(['zh-CN.pak', 'en-US.pak', 'en-GB.pak']);
    for (const f of fs.readdirSync(localesDir)) {
      if (!keep.has(f)) fs.rmSync(path.join(localesDir, f), { force: true });
    }
  }
  // macOS 的 locales 在 .app 内部，暂不裁剪（dmg 体积会大一些）
  if (platform === 'win64') {
    for (const f of ['setup.exe']) {
      const p = path.join(dir, f);
      if (fs.existsSync(p)) fs.rmSync(p, { force: true });
    }
  }
}

async function main() {
  const channel = (argValue('channel', 'Stable') || 'Stable').toLowerCase();
  const platform = argValue('platform', defaultPlatform());
  const force = process.argv.includes('--force');
  const dst = path.join(ROOT, `chrome-${platform}`);

  console.log(`[fetch-browser] 查询 Chrome for Testing 版本 …`);
  const res = await fetch(META_URL, { redirect: 'follow' });
  if (!res.ok) throw new Error(`版本清单拉取失败 ${res.status}`);
  const meta = await res.json();

  const ch = meta.channels[channelLabel(channel)];
  if (!ch) throw new Error(`未知 channel：${channel}`);
  const version = ch.version;
  const entry = (ch.downloads.chrome || []).find((d) => d.platform === platform);
  if (!entry) throw new Error(`版本 ${version} 没有 ${platform} 构建`);

  const versionFile = path.join(ROOT, 'VERSION');
  const existing = fs.existsSync(versionFile)
    ? fs.readFileSync(versionFile, 'utf-8').trim().split('\n')[0].trim()
    : '';
  if (!force && fs.existsSync(dst) && existing === version) {
    console.log(`[fetch-browser] 已是 ${version}，跳过（--force 可强制更新）`);
    return;
  }

  console.log(`[fetch-browser] 下载 ${version} ${platform} …`);
  const tmpZip = path.join(os.tmpdir(), `cft-${version}-${platform}.zip`);
  const { bytes } = await download(entry.url, tmpZip);
  console.log(`[fetch-browser] 下载完成 ${(bytes / 1024 / 1024).toFixed(1)} MB`);

  const stage = path.join(os.tmpdir(), `cft-${version}-${platform}-stage`);
  fs.rmSync(stage, { recursive: true, force: true });
  await extract(tmpZip, { dir: path.resolve(stage) });
  // 压缩包内统一有一层 chrome-<platform> 目录
  const inner = path.join(stage, `chrome-${platform}`);
  if (!fs.existsSync(inner)) throw new Error(`解压后未找到 chrome-${platform}`);

  if (fs.existsSync(dst)) fs.rmSync(dst, { recursive: true, force: true });
  fs.mkdirSync(ROOT, { recursive: true });
  fs.renameSync(inner, dst);
  trimTree(platform, dst);

  fs.writeFileSync(versionFile, `${version}\n`, 'utf-8');
  fs.writeFileSync(
    path.join(ROOT, 'CHROME_INFO.txt'),
    `version=${version}\nproduct=Google Chrome for Testing\nchannel=${channel}\nplatform=${platform}\nfetched_at=${new Date().toISOString()}\n`,
    'utf-8'
  );

  const sizeMB = (function sizeOf(dir) {
    let n = 0;
    for (const f of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, f.name);
      n += f.isDirectory() ? sizeOf(p) : fs.statSync(p).size;
    }
    return n / 1024 / 1024;
  })(dst);

  console.log(`[fetch-browser] 已内置 ${version} → ${dst}（${sizeMB.toFixed(0)} MB）`);

  // 版本落后自检：Chrome 默认自动更新，内置内核落后太多会是明显的异常特征
  const installed = installedChromeVersion();
  if (installed) {
    const lag = Number(installed.split('.')[0]) - Number(version.split('.')[0]);
    if (lag >= LAG_WARN_MAJOR) {
      console.warn(
        `[fetch-browser] ⚠ 内置内核（${version}）落后本机 Chrome（${installed}）${lag} 个大版本，建议发版前更新内置内核`
      );
    } else {
      console.log(`[fetch-browser] 版本对齐良好：内置 ${version} / 本机 ${installed}`);
    }
  } else if (process.platform === 'win32') {
    console.log('[fetch-browser] 本机未检测到正式版 Chrome，跳过版本对齐自检');
  }
}

main().catch((e) => {
  console.error(`[fetch-browser] 失败：${e.message}`);
  process.exit(1);
});
