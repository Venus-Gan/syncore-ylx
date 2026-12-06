import {createServer} from 'vite';

const port = Number(process.env.SYNCore_E2E_FRONTEND_PORT ?? 5173);

// 在同一个进程里启动 Vite，不再 spawn 子进程。
// Windows 上 Playwright 关闭 webServer 时只能强制杀进程；如果这里再套一层
// node 子进程，内层 Vite 会继续持有 stdio，导致 teardown 永远等不到 close。
const server = await createServer({
  server: {
    host: '127.0.0.1',
    port,
    strictPort: true,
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
