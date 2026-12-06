import {spawn} from 'node:child_process';
import {existsSync} from 'node:fs';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const port = process.env.SYNCore_E2E_FRONTEND_PORT ?? '5173';
const appDir = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'frontend');

// 直接执行 vite 的 JS 入口，不经过 pnpm 或 .cmd 包装。
// Windows 上 pnpm 是 .cmd 批处理，Node 自 18.20.2 起拒绝以 shell:false 直接 spawn，
// 会抛 EINVAL；这里统一用当前 node 解释器执行 vite/bin/vite.js，跨平台行为一致。
const viteBin = join(appDir, 'node_modules', 'vite', 'bin', 'vite.js');
if (!existsSync(viteBin)) {
  console.error(`找不到 vite 入口：${viteBin}，请先安装前端依赖。`);
  process.exit(1);
}

const child = spawn(
  process.execPath,
  [viteBin, '--host', '127.0.0.1', '--port', port],
  {
    cwd: appDir,
    stdio: 'inherit',
    shell: false,
  },
);
child.on('error', error => {
  console.error(`无法启动前端开发服务器：${error.message}`);
  process.exit(1);
});
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => {
    child.kill(signal);
    setTimeout(() => process.exit(0), 500).unref();
  });
}
child.on('exit', code => process.exit(code ?? 0));
