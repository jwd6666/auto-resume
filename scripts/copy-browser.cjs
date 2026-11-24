/**
 * 打包前处理浏览器相关产物（两件事）：
 *
 * 1. 校验随包内置的 Chrome 是否存在（backend/browsers）。内置 Chrome 是「用户零安装」的前提，
 *    缺失就直接让构建失败，避免发出一个点开就崩的安装包。缺失时执行：
 *        npm run build:browser:update
 * 2. 把 patchright 的 ffmpeg/winldd 拷进 backend/dist（chromium 默认不再拷贝 —— 运行时不使用它，
 *    内核统一走 backend/browsers，见 app/services/browser_path.py，可省 412MB）。
 *    需要保留 patchright 自带 chromium 时：COPY_PLAYWRIGHT_CHROMIUM=1 npm run build:browser
 *
 * 各平台 patchright 源路径：
 *   - win32  : %LOCALAPPDATA%\ms-playwright
 *   - darwin : ~/Library/Caches/ms-playwright
 *   - linux  : ~/.cache/ms-playwright
 */
const fs = require('fs');
const os = require('os');
const path = require('path');

const COPY_CHROMIUM = process.env.COPY_PLAYWRIGHT_CHROMIUM === '1';

function resolveSrc() {
  if (process.platform === 'win32') {
    const local = process.env.LOCALAPPDATA || path.join(process.env.USERPROFILE || os.homedir(), 'AppData', 'Local');
    return path.join(local, 'ms-playwright');
  }
  if (process.platform === 'darwin') {
    return path.join(os.homedir(), 'Library', 'Caches', 'ms-playwright');
  }
  return path.join(os.homedir(), '.cache', 'ms-playwright');
}

/** 内置 Chrome 的可执行文件路径（按平台） */
function bundledChromeExe() {
  const root = path.join(__dirname, '..', 'backend', 'browsers');
  if (process.platform === 'win32') return path.join(root, 'chrome-win64', 'chrome.exe');
  if (process.platform === 'darwin') {
    const arch = process.arch === 'arm64' ? 'mac-arm64' : 'mac-x64';
    return path.join(
      root, `chrome-${arch}`, 'Google Chrome for Testing.app', 'Contents', 'MacOS', 'Google Chrome for Testing'
    );
  }
  return path.join(root, 'chrome-linux64', 'chrome');
}

const SRC = resolveSrc();
const DST = path.join(__dirname, '..', 'backend', 'dist', 'auto-resume-backend', 'ms-playwright');

// ---- 1. 内置 Chrome 校验（先做，失败要尽早暴露） ----
const chromeExe = bundledChromeExe();
if (!fs.existsSync(chromeExe)) {
  console.error(`[copy-browser] 未找到内置 Chrome：${chromeExe}`);
  console.error('[copy-browser] 请先执行：npm run build:browser:update（会下载 Chrome for Testing 并内置）');
  process.exit(1);
}
const versionFile = path.join(__dirname, '..', 'backend', 'browsers', 'VERSION');
const bundledVersion = fs.existsSync(versionFile)
  ? fs.readFileSync(versionFile, 'utf-8').trim().split('\n')[0].trim()
  : '(未知版本)';
console.log(`[copy-browser] 内置 Chrome ${bundledVersion} ✓`);

// ---- 2. 拷贝 patchright 的辅助组件（默认不含 chromium） ----
if (!fs.existsSync(SRC)) {
  console.warn(`[copy-browser] patchright 目录不存在：${SRC}，跳过辅助组件拷贝`);
  console.warn('（不影响运行：内核走内置 Chrome，ffmpeg/winldd 仅录制视频时用到）');
  process.exit(0);
}

if (fs.existsSync(DST)) {
  console.log(`[copy-browser] 清理旧的 ${DST}`);
  fs.rmSync(DST, { recursive: true, force: true });
}
fs.mkdirSync(DST, { recursive: true });

const KEEP = (name) =>
  (COPY_CHROMIUM && /^chromium-\d+$/.test(name)) ||
  /^ffmpeg-\d+$/.test(name) ||
  /^winldd-\d+$/.test(name) ||
  name === '.links';

function copyRecursive(src, dst) {
  const stat = fs.lstatSync(src);
  if (stat.isSymbolicLink()) {
    const target = fs.readlinkSync(src);
    try {
      fs.symlinkSync(target, dst);
    } catch (e) {
      // 软链创建失败时退化为复制（macOS 偶有跨卷情况）
      const real = fs.realpathSync(src);
      copyRecursive(real, dst);
    }
    return;
  }
  if (stat.isDirectory()) {
    fs.mkdirSync(dst, { recursive: true });
    for (const f of fs.readdirSync(src)) {
      copyRecursive(path.join(src, f), path.join(dst, f));
    }
  } else {
    fs.copyFileSync(src, dst);
    if (process.platform !== 'win32') {
      try { fs.chmodSync(dst, stat.mode); } catch (_) {}
    }
  }
}

let total = 0;
for (const name of fs.readdirSync(SRC)) {
  if (!KEEP(name)) {
    console.log(`[copy-browser] 跳过 ${name}`);
    continue;
  }
  const sp = path.join(SRC, name);
  const dp = path.join(DST, name);
  console.log(`[copy-browser] 复制 ${name} ...`);
  copyRecursive(sp, dp);
  total += 1;
}

console.log(`[copy-browser] 完成，共 ${total} 项 → ${DST}`);
if (!COPY_CHROMIUM) {
  console.log('[copy-browser] 已跳过 patchright chromium（运行时不使用，内核走内置 Chrome for Testing）');
}
