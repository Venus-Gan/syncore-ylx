import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';

// 从 app/frontend 解析 Vite：本仓库依赖由 pnpm 提升，不能按 ESM 从 app/scripts
// 直接 import。createRequire 走 frontend 的依赖声明定位，跨平台一致。
// resolve 得到的是文件系统路径；Windows 上 import() 绝对路径必须是 file:// URL，
// 否则报 ERR_UNSUPPORTED_ESM_URL_SCHEME (protocol 'd:')，故统一经 pathToFileURL 转换。
const require = createRequire(new URL('../frontend/package.json', import.meta.url));
const {createServer} = await import(pathToFileURL(require.resolve('vite')).href);

const port = Number(process.env.SYNCore_E2E_FRONTEND_PORT ?? 5173);

// 在同一个进程里启动 Vite，不再 spawn 子进程。
// Windows 上 Playwright 关闭 webServer 时只能强制杀进程；如果这里再套一层
// node 子进程，内层 Vite 会继续持有 stdio，导致 teardown 永远等不到 close。
const server = await createServer({
  server: {
    host: '127.0.0.1',
    port,
    strictPort: true,
    // E2E runtime 数据不是前端源码；watcher 在 Windows 会持有目录句柄，阻止删除隔离。
    // 后端测试产物与数据目录也不是前端源码；从仓库根启动时 watch 覆盖整树，
    // .pytest_tmp 下海量临时文件会耗尽 inotify（~3.5 万 watcher/进程），必须排除。
    watch: {
      ignored: [
        '**/.e2e-data/**',
        '**/.e2e-tools/**',
        '**/.pytest_tmp/**',
        '**/app/backend/**',
        '**/design/**',
        '**/docs/**',
      ],
    },
  },
});

await server.listen();
server.printUrls();

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, async () => {
    await server.close();
    process.exit(0);
  });
}
