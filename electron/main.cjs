/**
 * Electron 主进程。
 * - 开发期：直接连 vite dev server (5173)，后端由 npm dev:py 单独启动
 * - 生产期：spawn 打包好的 auto-resume-backend.exe（含 patchright + chromium）；renderer 加载 frontend/dist
 */
const { app, BrowserWindow, shell, ipcMain, globalShortcut } = require('electron');
const path = require('path');
const fs = require('fs');
const crypto = require('crypto');
const http = require('http');
const https = require('https');
const { spawn, execSync } = require('child_process');

const isDev = process.env.NODE_ENV === 'development';
const BACKEND_PORT = 8765;
const FRONTEND_URL_DEV = 'http://127.0.0.1:5173';
const PROD_CLOUD_URL = 'https://agentht.jwdo.top';
const DEV_CLOUD_URL = 'http://127.0.0.1:8000';
// 云端管控服务器：开发环境 → 本地 127.0.0.1:8000；打包后 → 构建期固化的 cloud-config.json，兜底生产云端地址
// 环境变量最高优先（可覆盖），开发模式跳过配置文件直接走本地
function resolveCloudUrl() {
  if (process.env.AUTORESUME_CLOUD_URL) return process.env.AUTORESUME_CLOUD_URL;
  if (isDev) return DEV_CLOUD_URL;
  try {
    const cfg = JSON.parse(fs.readFileSync(path.join(__dirname, 'cloud-config.json'), 'utf-8'));
    if (cfg.cloudUrl) return cfg.cloudUrl;
  } catch { /* 无配置文件（未执行过打包） */ }
  return PROD_CLOUD_URL;
}
const CLOUD_URL = resolveCloudUrl();
// 应用版本号：与 package.json 的 version 一致，透传给 sidecar 用于更新检查对比
const APP_VERSION = app.getVersion() || '0.0.0-dev';
// 本地 sidecar 访问令牌：每次启动随机生成，注入 sidecar 并经 IPC 暴露给 renderer，
// 防止本机其他程序直接调用 sidecar 接口（读取简历、任务配置等）
const API_TOKEN = crypto.randomBytes(32).toString('hex');

let mainWindow = null;
let pyProcess = null;

// 后端冷启动（PyInstaller onedir + 杀软扫描）在慢机器上可能超过 30 秒，这里放宽到 2 分钟；
// 同时若后端进程提前退出，立刻失败，不傻等
const BACKEND_WAIT_MAX_ATTEMPTS = 120;
const BACKEND_WAIT_INTERVAL_MS = 1000;

/** 启动页：窗口先显示「正在启动」，后端就绪后再加载正式页面 */
function renderLoadingPage(state, detail) {
  const title = state === 'error' ? '后端启动失败' : '正在启动…';
  const color = state === 'error' ? '#ef4444' : '#6366f1';
  const html = `<!doctype html><html><head><meta charset="utf-8"><style>
    html,body{height:100%;margin:0;background:#0f172a;color:#e2e8f0;font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
    .wrap{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:18px;padding:32px;box-sizing:border-box}
    .spinner{width:42px;height:42px;border-radius:50%;border:4px solid rgba(99,102,241,.25);border-top-color:${color};animation:spin 1s linear infinite}
    h1{font-size:16px;font-weight:600;margin:0}
    p{font-size:13px;color:#94a3b8;margin:0;text-align:center;line-height:1.7;white-space:pre-wrap;max-width:560px}
    @keyframes spin{to{transform:rotate(360deg)}}
  </style></head><body><div class="wrap">
    ${state === 'error' ? '' : '<div class="spinner"></div>'}
    <h1>${title}</h1><p>${detail || ''}</p>
  </div></body></html>`;
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(html));
  }
}

/**
 * 清理上一次异常退出残留在 BACKEND_PORT 上的后端进程。
 * 残留进程持有旧令牌，新启动的后端又绑不上端口，表现为「窗口能开、所有请求 401/失败」。
 * 仅结束进程名为 auto-resume-backend.exe 的监听者，不碰其他程序。
 */
function killStaleBackendOnPort(port) {
  if (process.platform !== 'win32') return;
  try {
    const out = execSync('netstat -ano -p tcp', { encoding: 'utf8', windowsHide: true });
    const pids = new Set();
    for (const line of out.split('\n')) {
      const parts = line.trim().split(/\s+/);
      // 形如：TCP    127.0.0.1:8765    0.0.0.0:0    LISTENING    12345
      if (parts.length >= 5 && parts[0] === 'TCP' && parts[1].endsWith(`:${port}`) && parts[3] === 'LISTENING') {
        pids.add(parts[4]);
      }
    }
    for (const pid of pids) {
      const info = execSync(`tasklist /FI "PID eq ${pid}" /FO CSV /NH`, { encoding: 'utf8', windowsHide: true });
      if (/auto-resume-backend\.exe/i.test(info)) {
        execSync(`taskkill /PID ${pid} /T /F`, { windowsHide: true });
        console.log(`[backend] 已清理残留后端进程 pid=${pid}`);
      }
    }
  } catch (_) { /* netstat 不可用等情况忽略 */ }
}

/** 读取 backend.log 末尾若干行，用于启动失败时提示 */
function readBackendLogTail(lines = 12) {
  try {
    const logPath = path.join(app.getPath('userData'), 'backend.log');
    if (!fs.existsSync(logPath)) return '';
    const arr = fs.readFileSync(logPath, 'utf8').split('\n').filter(Boolean);
    return arr.slice(-lines).join('\n');
  } catch (_) {
    return '';
  }
}

/**
 * 打包后的 backend 路径。electron-builder 会把 backend/dist/auto-resume-backend
 * 整个目录拷到 resources/backend，里面是 PyInstaller onedir 输出（含 ms-playwright）。
 * 开发期不进入此函数。
 *
 * 跨平台：Windows 是 .exe，macOS/Linux 是无扩展名的可执行文件。
 */
function resolveBackendExePath() {
  const exeName = process.platform === 'win32' ? 'auto-resume-backend.exe' : 'auto-resume-backend';
  if (app.isPackaged) {
    return path.join(process.resourcesPath, 'backend', exeName);
  }
  return path.join(__dirname, '..', 'backend', 'dist', 'auto-resume-backend', exeName);
}

/**
 * 启动本地后端。
 * 返回 true 表示进程已拉起；返回 false 表示找不到后端可执行文件（未执行 build:py 或安装包损坏）。
 * 开发期后端由 npm run dev:py 单独启动，这里不处理。
 *
 * @param {string} [bundledChromeDir] 浏览器内核目录（用户数据目录）。
 *   存在时注入 AUTORESUME_BUNDLED_CHROME_DIR，backend 的 browser_path.bundled_root() 会优先读它。
 *   不传则回退到 exe 同级的 resources/backend/browsers（完整内置包行为）。
 */
function startPythonBackend(bundledChromeDir) {
  if (isDev) return false;
  const exePath = resolveBackendExePath();
  if (!fs.existsSync(exePath)) {
    console.error('[backend] 未找到 backend exe，请先执行 npm run build:py');
    return false;
  }
  killStaleBackendOnPort(BACKEND_PORT);
  const logFile = fs.openSync(path.join(app.getPath('userData'), 'backend.log'), 'a');
  const extraEnv = bundledChromeDir ? { AUTORESUME_BUNDLED_CHROME_DIR: bundledChromeDir } : {};
  pyProcess = spawn(exePath, [], {
    cwd: path.dirname(exePath),
    stdio: ['ignore', logFile, logFile],
    windowsHide: true,
    env: { ...process.env, ...extraEnv, AUTORESUME_PORT: String(BACKEND_PORT), AUTORESUME_CLOUD_URL: CLOUD_URL, AUTORESUME_APP_VERSION: APP_VERSION, AUTORESUME_API_TOKEN: API_TOKEN },
  });
  pyProcess.on('exit', (code) => {
    console.log(`[backend] exited with ${code}`);
    pyProcess = null;
  });
  return true;
}

/**
 * 等后端 /health 就绪。
 * 返回 'ok' | 'timeout' | 'exited'：后端进程中途退出时立即返回 exited，不再傻等到超时。
 */
function waitForBackend(maxRetries = BACKEND_WAIT_MAX_ATTEMPTS, interval = BACKEND_WAIT_INTERVAL_MS) {
  return new Promise((resolve) => {
    let attempts = 0;
    let finished = false;
    const done = (r) => { if (!finished) { finished = true; resolve(r); } };
    function check() {
      if (finished) return;
      attempts++;
      const req = http.get(
        `http://127.0.0.1:${BACKEND_PORT}/health`,
        { headers: { 'X-Api-Token': API_TOKEN } },
        (res) => {
          const ok = res.statusCode === 200;
          res.resume();
          if (ok) { done('ok'); return; }
          retry();
        }
      );
      req.on('error', () => retry());
      req.setTimeout(2000, () => { req.destroy(); retry(); });
    }
    function retry() {
      if (finished) return;
      // 进程已退出且不再启动：立刻判定失败（常见：文件损坏 / 被杀软拦截）
      if (!pyProcess) { done('exited'); return; }
      if (attempts >= maxRetries) {
        done('timeout');
      } else {
        setTimeout(check, interval);
      }
    }
    check();
  });
}

/**
 * 确保浏览器内核就绪（仅生产环境）。
 *
 * 优先使用 exe 同级的完整内置包（resources/backend/browsers），命中则直接返回空字符串，
 * backend 会走默认查找逻辑。
 *
 * 轻量包没有内置目录，会退到「用户数据目录」：把随包附带的 browsers-win64.zip 解压过去，
 * 再返回该路径供 startPythonBackend 注入 AUTORESUME_BUNDLED_CHROME_DIR。
 *
 * 为什么放用户数据目录而不是安装目录：
 *   - NSIS perMachine=false 时安装目录可能无写权限（装在 Program Files 的情况）
 *   - 升级/卸载不会误删用户已下载好的内核，重装后可直接复用
 *   - 杀软对「程序往自己安装目录写 exe」比对「往用户数据目录写」更敏感
 *
 * 返回 '' 表示使用内置目录；返回路径表示需要注入；抛错表示无法就绪。
 */
async function ensureBrowserReady() {
  if (isDev) return '';

  // 1) 完整内置包：直接可用
  const builtIn = path.join(process.resourcesPath, 'backend', 'browsers', 'chrome-win64', 'chrome.exe');
  if (fs.existsSync(builtIn)) {
    console.log('[browser] 使用随包内置内核');
    return '';
  }

  // 2) 用户数据目录（轻量包首次解压后会命中）
  const destDir = path.join(app.getPath('userData'), 'browsers');
  const bundledZip = path.join(process.resourcesPath, 'browsers-win64.zip');
  const hasZip = fs.existsSync(bundledZip);
  const onlineUrl = process.env.AUTORESUME_BROWSER_URL || '';
  if (!hasZip && !onlineUrl) {
    // 既没有内置目录、也没有 zip、也没有在线地址：无法自动修复，给出可操作提示
    return '';
  }

  const { ensureBrowser, isReady } = require('../scripts/browser-download.cjs');
  if (isReady(destDir)) return destDir;

  renderLoadingPage(
    'loading',
    '首次启动需要准备浏览器内核（约 1–3 分钟）。\n' +
    '这是为了减少安装包体积、降低杀毒软件误报。\n' +
    '期间若弹出安全软件提示，请选择「允许」；完成后软件会自动进入主界面。',
  );

  await ensureBrowser({
    destDir,
    bundledZip: hasZip ? bundledZip : null,
    downloadUrl: onlineUrl || null,
    onProgress: (received, total) => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        const mb = (received / 1024 / 1024).toFixed(0);
        const totalMb = total ? ` / ${(total / 1024 / 1024).toFixed(0)} MB` : ' MB';
        renderLoadingPage('loading', `正在下载浏览器内核：${mb}${totalMb}\n请保持网络畅通。`);
      }
    },
  });
  return destDir;
}

function loadRenderer() {
  if (isDev) {
    mainWindow.loadURL(FRONTEND_URL_DEV);
    mainWindow.webContents.openDevTools({ mode: 'detach' });
    return;
  }
  // 打包后：renderer 走 frontend/dist 静态文件
  const indexHtml = app.isPackaged
    ? path.join(process.resourcesPath, 'app.asar.unpacked', 'frontend', 'dist', 'index.html')
    : path.join(__dirname, '..', 'frontend', 'dist', 'index.html');
  // electron-builder 默认会把 frontend/dist 打入 asar；通过 files 字段保证可读取
  mainWindow.loadFile(fs.existsSync(indexHtml) ? indexHtml : path.join(__dirname, '..', 'frontend', 'dist', 'index.html'));
}

function createMainWindow() {
  mainWindow = new BrowserWindow({
    width: 1180,
    height: 820,
    minWidth: 960,
    minHeight: 640,
    title: 'BOSS 直聘 自动招呼助手',
    backgroundColor: '#f6f8fc',
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      webviewTag: true,
      preload: path.join(__dirname, 'preload.cjs'),
    },
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });
  // 不在这里加载页面：开发期由 loadRenderer() 连 vite；
  // 打包后先显示启动页，等后端 /health 就绪后再 loadRenderer()，避免渲染层在后端未就绪时提前发请求
}

// 单实例锁：双击两次 exe 时，第二个实例不再再起一个后端（会和第一个抢 8765 端口，导致两边都连不上），
// 而是把已经打开的窗口拉到前台
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
  app.whenReady().then(async () => {
  // 禁用代理，避免 Clash 等系统代理拦截 localhost 请求导致 Failed to fetch
  const { session, dialog } = require('electron');
  session.defaultSession.setProxy({ proxyRules: 'direct://' });

  createMainWindow();

  if (isDev) {
    loadRenderer();
  } else {
    // 先显示启动页（窗口立刻可见，用户不会以为没反应），后端就绪后再加载正式页面
    renderLoadingPage('loading', '正在启动本地服务，首次启动或杀毒软件扫描时可能需要 1 分钟左右…');

    // 轻量包：先把内核部署到用户数据目录，拿到路径后注入给 backend
    let chromeDir = '';
    try {
      chromeDir = await ensureBrowserReady();
    } catch (e) {
      renderLoadingPage(
        'error',
        '浏览器内核准备失败：' + (e && e.message ? e.message : String(e)) +
        '\n\n处理方法：\n' +
        '1. 若杀毒软件弹窗，请选择「允许程序所有操作」\n' +
        '2. 检查网络后重启软件\n' +
        '3. 仍失败可下载完整版安装包（自带内核，无需解压）',
      );
      dialog.showErrorBox('内核准备失败', String(e && e.message ? e.message : e));
      return;
    }

    const started = startPythonBackend(chromeDir);
    // 后端可执行文件缺失时不再等待，直接给出准确原因
    const result = started ? await waitForBackend() : 'missing';
    if (result !== 'ok') {
      const tail = readBackendLogTail();
      const reason =
        result === 'missing'
          ? '未找到后端程序（backend/auto-resume-backend），安装包可能不完整，请重新安装。'
          : result === 'exited'
            ? '后端进程启动后立即退出。'
            : '等待后端就绪超时（2 分钟）。';
      const causes =
        result === 'missing'
          ? ''
          : '\n\n可能原因：\n' +
            '1. 安全软件拦截了本地服务（360 / 电脑管家 / 火绒会默认拦截陌生程序联网）\n' +
            '   → 请在弹窗中选择「允许」；若已被静默拦截，到安全软件的「信任区/白名单」中添加本程序\n' +
            '2. 端口被其他程序占用（可重启电脑后再试）\n' +
            '3. 后端文件损坏（重装软件）\n\n';
      renderLoadingPage(
        'error',
        reason + causes +
        (tail ? `日志末尾：\n${tail}` : `日志文件：${path.join(app.getPath('userData'), 'backend.log')}`),
      );
      dialog.showErrorBox(
        '后端启动失败',
        `无法连接到 http://127.0.0.1:${BACKEND_PORT}/health\n\n` +
        reason + '\n' +
        (result === 'missing'
          ? ''
          : '可能原因：\n' +
            '1. 安全软件拦截了本地服务联网（360 / 电脑管家 / 火绒常见）——请添加信任\n' +
            '2. 端口被占用\n3. 后端文件损坏\n\n') +
        `日志文件：${path.join(app.getPath('userData'), 'backend.log')}`
      );
    } else {
      loadRenderer();
    }
  }

  // IPC: 同步返回 sidecar 访问令牌（renderer 的 fetch/WS 需携带）
  ipcMain.on('get-api-token', (event) => {
    event.returnValue = API_TOKEN;
  });

  // IPC: 在系统浏览器中打开本地 HTML 文件并发送 Ctrl+P 打印
  // 安全：仅允许打开简历目录内的 .html 文件，路径全部来自后端返回值，
  // 且用 shell.openPath 打开而非拼接 shell 命令（防命令注入）
  const resumeStoreRoot = () =>
    isDev
      ? path.join(__dirname, '..', 'backend', 'data', 'resume_store')
      : path.join(app.getPath('appData'), 'AutoResume', 'resume_store');

  ipcMain.handle('open-local-file-and-print', async (_event, filePath) => {
    if (typeof filePath !== 'string' || !path.isAbsolute(filePath) || !fs.existsSync(filePath)) {
      return { ok: false, error: '文件不存在' };
    }
    const resolved = path.resolve(filePath);
    const rel = path.relative(resumeStoreRoot(), resolved);
    if (rel.startsWith('..') || path.isAbsolute(rel) || !resolved.toLowerCase().endsWith('.html')) {
      return { ok: false, error: '仅允许打开简历目录内的 HTML 文件' };
    }
    try {
      const openErr = await shell.openPath(resolved);
      if (openErr) return { ok: false, error: openErr };
      // 等待浏览器加载后发送打印快捷键（命令为静态字符串，无用户输入，无注入风险）
      const { exec } = require('child_process');
      const platform = process.platform;
      setTimeout(() => {
        try {
          if (platform === 'win32') {
            exec("powershell -Command \"Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait('^p')\"");
          } else if (platform === 'darwin') {
            exec("osascript -e 'tell application \"System Events\" to keystroke \"p\" using command down'");
          }
        } catch (_) { /* noop */ }
      }, 2000);
      return { ok: true };
    } catch (e) {
      return { ok: false, error: String(e) };
    }
  });

  // IPC: 在系统默认浏览器中打开外部链接（更新下载等）
  ipcMain.handle('open-external', async (_event, url) => {
    if (typeof url !== 'string' || !/^https?:\/\//i.test(url)) {
      return { ok: false, error: '仅支持 http/https 链接' };
    }
    await shell.openExternal(url);
    return { ok: true };
  });

  // IPC: 站内更新 —— 下载安装包到临时目录 → 静默安装（/S --updated）→ 退出应用，安装器完成后自动重新拉起
  ipcMain.handle('download-update', async (_event, url) => {
    if (typeof url !== 'string' || !/^https?:\/\//i.test(url)) {
      return { ok: false, error: '仅支持 http/https 链接' };
    }
    if (!app.isPackaged) {
      return { ok: false, error: '开发模式不支持站内安装，请在浏览器下载' };
    }
    try {
      const dir = path.join(app.getPath('temp'), 'auto-resume-update');
      fs.mkdirSync(dir, { recursive: true });
      const file = await downloadToFile(url, dir, (p) => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send('update-download-progress', p);
        }
      });
      // electron-builder 的 NSIS 安装器：/S 静默；--updated 表示安装完成后自动重新启动应用
      const child = spawn(file, ['/S', '--updated'], { detached: true, stdio: 'ignore', windowsHide: true });
      child.unref();
      // 稍等让安装器进程起来，再关闭自身（安装器静默模式下也会主动结束残留的旧进程）
      setTimeout(() => { killBackend(); app.quit(); }, 800);
      return { ok: true, path: file };
    } catch (e) {
      return { ok: false, error: String((e && e.message) || e) };
    }
  });

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createMainWindow();
  });
  });
}

/**
 * 下载安装包到本地文件（支持 301/302 跳转，最多 5 跳）。
 * 先写 .part，下载完成且大小 > 0 后改名为 .exe，避免半截文件被当成安装包执行。
 * onProgress({ received, total, percent }) 实时回传进度；total 未知时为 0。
 */
function downloadToFile(url, dir, onProgress, redirectsLeft = 5) {
  return new Promise((resolve, reject) => {
    const mod = url.startsWith('https://') ? https : http;
    const req = mod.get(url, { timeout: 30000 }, (res) => {
      if ([301, 302, 303, 307, 308].includes(res.statusCode) && res.headers.location) {
        res.resume();
        if (redirectsLeft <= 0) return reject(new Error('下载跳转次数过多'));
        const next = new URL(res.headers.location, url).toString();
        if (!/^https?:\/\//i.test(next)) return reject(new Error('下载链接跳转到了非 http(s) 地址'));
        return resolve(downloadToFile(next, dir, onProgress, redirectsLeft - 1));
      }
      if (res.statusCode !== 200) {
        res.resume();
        return reject(new Error(`下载失败：HTTP ${res.statusCode}`));
      }
      // 文件名：URL 里以 .exe 结尾就用原名，否则用固定名
      let base = '';
      try { base = decodeURIComponent(new URL(url).pathname.split('/').pop() || ''); } catch (_) { /* noop */ }
      if (!/\.exe$/i.test(base)) base = 'auto-resume-setup.exe';
      const partPath = path.join(dir, base + '.part');
      const finalPath = path.join(dir, base);
      const total = Number(res.headers['content-length'] || 0);
      let received = 0;
      let lastEmit = 0;
      const ws = fs.createWriteStream(partPath);
      res.on('data', (chunk) => {
        received += chunk.length;
        ws.write(chunk);
        const now = Date.now();
        if (now - lastEmit > 200) {
          lastEmit = now;
          try { onProgress({ received, total, percent: total ? Math.floor((received / total) * 100) : 0 }); } catch (_) { /* noop */ }
        }
      });
      res.on('end', () => {
        ws.end(() => {
          try {
            if (received <= 0) throw new Error('下载到的文件为空');
            if (total && received !== total) throw new Error(`下载不完整（${received}/${total} 字节）`);
            fs.renameSync(partPath, finalPath);
            try { onProgress({ received, total: total || received, percent: 100 }); } catch (_) { /* noop */ }
            resolve(finalPath);
          } catch (e) {
            try { fs.unlinkSync(partPath); } catch (_) { /* noop */ }
            reject(e);
          }
        });
      });
      res.on('error', (e) => { try { fs.unlinkSync(partPath); } catch (_) { /* noop */ } reject(e); });
      req.on('error', (e) => { try { fs.unlinkSync(partPath); } catch (_) { /* noop */ } reject(e); });
    });
    req.on('timeout', () => req.destroy(new Error('下载超时')));
    req.on('error', reject);
  });
}

function killBackend() {
  if (!pyProcess) return;
  const pid = pyProcess.pid;
  try {
    if (process.platform === 'win32' && pid) {
      // TerminateProcess 不会终止子进程，必须用 taskkill /T 结束整个进程树
      // （backend 会 spawn Chromium，残留进程会锁住 ms-playwright 文件导致覆盖安装失败）
      require('child_process').exec(`taskkill /PID ${pid} /T /F`);
    } else {
      pyProcess.kill();
    }
  } catch (_) { /* noop */ }
  pyProcess = null;
}

app.on('window-all-closed', () => {
  // macOS 习惯：关闭最后一个窗口不退出 app；其他平台直接退出
  if (process.platform === 'darwin') return;
  killBackend();
  app.quit();
});

// macOS 上 quit 时确保后端被回收
app.on('before-quit', killBackend);
app.on('will-quit', killBackend);
