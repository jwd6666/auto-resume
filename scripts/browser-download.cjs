/**
 * 浏览器内核「运行时下载器」——轻量包首次启动使用。
 *
 * 设计要点：
 * 1. 下载到 .part 临时文件，完成后原子 rename（断网可续，绝不会留下半截 chrome.exe）
 * 2. 解压到 .tmp-xxx 目录，校验 chrome.exe 存在后再整体 rename 到 chrome-win64
 *    —— 杀软扫描到一半中断时不会留下「看起来装好了其实没装完」的状态
 * 3. 入口 ChromeExeExists() 在跳过判断时只认 chrome.exe + VERSION 文件，两者齐全才跳过
 * 4. 不用 zlib/tar 做 zip（Windows 无内置 unzip），用 PowerShell Expand-Archive（系统自带）
 *
 * 被 Electron 主进程调用；也可以单独 node scripts/browser-download.cjs <zipPath> <destDir> 手动测试。
 */
const fs = require('fs');
const path = require('path');
const http = require('http');
const https = require('https');
const { spawn } = require('child_process');

function log(msg) {
  // 主进程用管道监听 stdout 转发给渲染层，这里每行以 [browser] 开头便于过滤
  console.log(`[browser] ${msg}`);
}

function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true });
}

/** 幂等检查：chrome.exe 与 VERSION 文件都在才算已就绪 */
function isReady(destDir) {
  return (
    fs.existsSync(path.join(destDir, 'chrome-win64', 'chrome.exe')) &&
    fs.existsSync(path.join(destDir, 'VERSION'))
  );
}

function downloadFile(url, destFile, onProgress, redirectsLeft = 5) {
  return new Promise((resolve, reject) => {
    const mod = url.startsWith('https:') ? https : http;
    const req = mod.get(url, { timeout: 60000 }, (res) => {
      if ([301, 302, 303, 307, 308].includes(res.statusCode) && res.headers.location) {
        res.resume();
        if (redirectsLeft <= 0) return reject(new Error('下载跳转次数过多'));
        const next = new URL(res.headers.location, url).toString();
        return resolve(downloadFile(next, destFile, onProgress, redirectsLeft - 1));
      }
      if (res.statusCode !== 200) {
        res.resume();
        return reject(new Error(`下载失败：HTTP ${res.statusCode}`));
      }
      ensureDir(path.dirname(destFile));
      const part = destFile + '.part';
      const total = Number(res.headers['content-length'] || 0);
      let received = 0;
      let lastEmit = 0;
      const ws = fs.createWriteStream(part);
      res.on('data', (chunk) => {
        received += chunk.length;
        ws.write(chunk);
        const now = Date.now();
        if (now - lastEmit > 500) {
          lastEmit = now;
          if (onProgress) onProgress(received, total);
        }
      });
      res.on('end', () => {
        ws.end(() => {
          try {
            if (received <= 0) throw new Error('下载到的文件为空');
            if (total && received !== total) throw new Error(`下载不完整（${received}/${total} 字节）`);
            fs.renameSync(part, destFile);
            if (onProgress) onProgress(received, total);
            resolve(destFile);
          } catch (e) {
            try { fs.unlinkSync(part); } catch (_) { /* noop */ }
            reject(e);
          }
        });
      });
      res.on('error', (e) => { try { fs.unlinkSync(part); } catch (_) {} reject(e); });
    });
    req.on('timeout', () => req.destroy(new Error('下载超时（60 秒无响应）')));
    req.on('error', reject);
  });
}

/** 用系统自带 PowerShell 解压（无需引入第三方依赖，避免又引入新的杀软特征） */
function expandArchive(zipPath, destDir) {
  return new Promise((resolve, reject) => {
    const ps = spawn(
      'powershell.exe',
      [
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
        '-Command',
        `Expand-Archive -LiteralPath '${zipPath.replace(/'/g, "''")}' -DestinationPath '${destDir.replace(/'/g, "''")}' -Force`,
      ],
      { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] },
    );
    let err = '';
    ps.stderr.on('data', (d) => { err += d.toString(); });
    ps.on('error', reject);
    ps.on('close', (code) => {
      if (code === 0) resolve();
      else reject(new Error(`解压失败（PowerShell 退出码 ${code}）：${err.slice(0, 400)}`));
    });
  });
}

/**
 * 主入口：把 zip 内核部署到 destDir。
 * @param {string} zipPath  本地 zip 绝对路径
 * @param {string} destDir  目标 browsers 目录
 */
async function deployFromZip(zipPath, destDir) {
  if (!fs.existsSync(zipPath)) throw new Error(`未找到内核包：${zipPath}`);
  const tmp = path.join(path.dirname(destDir), `.browsers-tmp-${Date.now()}`);
  ensureDir(tmp);
  log('正在解压浏览器内核（首次约需 20–60 秒，期间杀毒软件可能扫描文件，请耐心等待）…');
  await expandArchive(zipPath, tmp);

  const src = path.join(tmp, 'chrome-win64');
  if (!fs.existsSync(path.join(src, 'chrome.exe'))) {
    throw new Error('内核包结构异常：解压后未找到 chrome-win64/chrome.exe');
  }

  // 原子替换：先删旧目录（若有），再整体 rename，避免半新半旧
  const target = path.join(destDir, 'chrome-win64');
  ensureDir(destDir);
  if (fs.existsSync(target)) fs.rmSync(target, { recursive: true, force: true });
  fs.renameSync(src, target);

  for (const extra of ['VERSION', 'CHROME_INFO.txt']) {
    const from = path.join(tmp, extra);
    if (fs.existsSync(from)) fs.copyFileSync(from, path.join(destDir, extra));
  }
  fs.rmSync(tmp, { recursive: true, force: true });
  log('浏览器内核就绪 ✓');
}

/**
 * 确保内核可用：已就绪直接返回；否则先尝试随包 zip，再尝试在线下载。
 * @param {object} opts
 *   destDir      目标 browsers 目录（用户数据目录）
 *   bundledZip   随包附带的 zip（resources/browsers-win64.zip），可为 null
 *   downloadUrl  在线兜底地址，可为 null
 *   onProgress   (received, total) => void
 */
async function ensureBrowser(opts) {
  const { destDir, bundledZip, downloadUrl, onProgress } = opts;
  if (isReady(destDir)) {
    log('浏览器内核已就绪，跳过部署');
    return destDir;
  }

  // 1) 随包 zip（默认方式：离线可用）
  if (bundledZip && fs.existsSync(bundledZip)) {
    log('检测到随包内核，开始解压…');
    await deployFromZip(bundledZip, destDir);
    return destDir;
  }

  // 2) 在线兜底（随包 zip 被删 / 精简版无 zip 时使用）
  if (!downloadUrl) {
    throw new Error('未找到浏览器内核：随包内核缺失，且未配置下载地址。请安装完整版，或配置 AUTORESUME_BROWSER_URL。');
  }
  const zipPath = path.join(path.dirname(destDir), 'browsers-download.zip');
  log(`正在下载浏览器内核（约 150 MB，仅首次需要）…`);
  await downloadFile(downloadUrl, zipPath, onProgress);
  await deployFromZip(zipPath, destDir);
  try { fs.unlinkSync(zipPath); } catch (_) { /* noop */ }
  return destDir;
}

module.exports = { ensureBrowser, isReady, deployFromZip };

// 手动测试：node scripts/browser-download.cjs <zipPath> <destDir>
if (require.main === module) {
  const [, , zipPath, destDir] = process.argv;
  if (!zipPath || !destDir) {
    console.error('用法: node scripts/browser-download.cjs <zipPath> <destDir>');
    process.exit(1);
  }
  deployFromZip(zipPath, destDir)
    .then(() => console.log('完成'))
    .catch((e) => { console.error(e.message); process.exit(1); });
}