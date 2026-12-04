import {spawn} from 'node:child_process';

const port = process.env.SYNCore_E2E_FRONTEND_PORT ?? '5173';
const pnpm = process.platform === 'win32' ? 'pnpm.cmd' : 'pnpm';
const child = spawn(pnpm, ['--filter', '@syncore-ylx/web', 'dev', '--', '--host', '127.0.0.1', '--port', port], {
  stdio: 'inherit',
  shell: false,
});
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