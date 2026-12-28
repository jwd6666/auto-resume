/**
 * 轻量打包前置脚本：把 backend/browsers 压成 backend/browsers-win64.zip。
 *
 * 为什么要这一步：
 *   安装包里直接塞几百个 Chromium 文件，是杀软「下载器/木马」的典型特征；
 *   压成单个 zip 后，安装包只多一个数据文件，文件数从 ~1500 降到 ~10，
 *   NSIS 安装器写入磁盘的动作大幅收敛，误报率与安装耗时都会明显下降。
 *
 * 用法：npm run build:browsers:zip
 * 产物：backend/browsers-win64.zip + backend/browsers-sha256.txt
 *
 * 该脚本不需要第三方 zip 依赖，使用系统自带 PowerShell Compress-Archive。
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { spawn } = require('child_process');

const ROOT = path.join(__dirname, '..');
const SRC = path.join(ROOT, 'backend', 'browsers');
const ZIP = path.join(ROOT, 'backend', 'browsers-win64.zip');
const HASH = path.join(ROOT, 'backend', 'browsers-sha256.txt');

function run(cmd, args) {
  return new Promise((resolve, reject) => {
    const ps = spawn(cmd, args, { stdio: ['ignore', 'inherit', 'inherit'], windowsHide: true });
    ps.on('error', reject);
    ps.on('close', (code) => (code === 0 ? resolve() : reject(new Error(`${cmd} 退出码 ${code}`))));
  });
}

(async () => {
  const chromeExe = path.join(SRC, 'chrome-win64', 'chrome.exe');
  if (!fs.existsSync(chromeExe)) {
    console.error('[pack-browsers] 未找到内置 Chrome：' + chromeExe);
    console.error('[pack-browsers] 请先执行：npm run build:browser:update');
    process.exit(1);
  }

  // 先删旧 zip，否则 Compress-Archive -Update 会留下历史文件
  if (fs.existsSync(ZIP)) fs.rmSync(ZIP, { force: true });

  console.log('[pack-browsers] 正在压缩内核（首次约 30–90 秒）…');
  await run('powershell.exe', [
    '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
    '-Command',
    `Compress-Archive -Path '${SRC.replace(/'/g, "''")}\\*' -DestinationPath '${ZIP.replace(/'/g, "''")}' -CompressionLevel Optimal -Force`,
  ]);

  const sha = crypto.createHash('sha256').update(fs.readFileSync(ZIP)).digest('hex');
  fs.writeFileSync(HASH, `${sha}  browsers-win64.zip\n`, 'utf-8');

  const mb = (fs.statSync(ZIP).size / 1024 / 1024).toFixed(1);
  console.log(`[pack-browsers] 完成：${ZIP}（${mb} MB）`);
  console.log(`[pack-browsers] SHA256 已写入：${HASH}`);
  console.log('[pack-browsers] 请把该 zip 一并放入下载页，供「在线兜底」使用。');
})().catch((e) => {
  console.error('[pack-browsers] 失败：' + e.message);
  process.exit(1);
});