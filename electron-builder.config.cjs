/**
 * 轻量版打包配置（仅 Windows）。
 *
 * 与 package.json 内置配置的关系：
 *   - 本文件 require 进来后展开 package.json 的 build 字段作为基座，只覆写差异项；
 *   - 常规 `npm run dist:win`（完整包，内置解压好的 Chromium）完全不受影响；
 *   - 只有 `npm run dist:win:lite`（带 BROWSERS_MODE=archive）会走这里。
 *
 * 核心差异：
 *   1. 不再把 backend/browsers（约 1500 个文件的 Chromium 目录）塞进 extraResources，
 *      改成附带一个 backend/browsers-win64.zip（单个数据文件）。
 *   2. 首次启动由 Electron 主进程把 zip 解压到用户数据目录，再注入
 *      AUTORESUME_BUNDLED_CHROME_DIR 让 backend 找到内核（见 electron/main.cjs）。
 *
 * 效果：安装包文件数从 ~1500 降到 ~10，体积从 ~400MB 降到 ~200MB，
 *       且不再出现「安装器释放数百个可执行文件」这一高危杀软特征。
 */
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname);
const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf-8'));
const base = pkg.build;

const mode = process.env.BROWSERS_MODE || 'archive';
if (mode !== 'archive') {
  console.warn('[electron-builder.config] BROWSERS_MODE 非 archive，轻量配置可能不是你想要的');
}

const zipPath = path.join(root, 'backend', 'browsers-win64.zip');
if (!fs.existsSync(zipPath)) {
  console.error('[electron-builder.config] 缺少 backend/browsers-win64.zip，请先执行 npm run build:browsers:zip');
  process.exit(1);
}

module.exports = {
  ...base,
  // 产物名区分，避免覆盖完整包
  win: {
    ...base.win,
    artifactName: '${productName}-Lite-Setup-${version}.${ext}',
  },
  extraResources: [
    // 1. 后端 onedir 输出（不含浏览器）
    base.extraResources[0],
    // 2. 内核 zip：作为单个数据文件附带，安装时只是复制，不释放任何 exe
    {
      from: 'backend/browsers-win64.zip',
      to: 'browsers-win64.zip',
    },
    {
      from: 'backend/browsers-sha256.txt',
      to: 'browsers-sha256.txt',
      // 该文件可能不存在（用户跳过了 pack 脚本），用 filter 忽略缺失
      filter: ['**/*'],
    },
  ],
};