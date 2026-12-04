import {spawn} from 'node:child_process';

const port = process.env.SYNCore_E2E_FRONTEND_PORT ?? '5173';
const child = spawn('pnpm', ['--filter', '@syncore-ylx/web', 'dev', '--', '--host', '127.0.0.1', '--port', port], {
  stdio: 'inherit',
  shell: false,
});
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => {
    child.kill(signal);
    setTimeout(() => process.exit(0), 500).unref();
  });
}
child.on('exit', code => process.exit(code ?? 0));