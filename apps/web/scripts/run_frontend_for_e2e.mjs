import {spawn} from 'node:child_process';

const child = spawn('pnpm', ['--filter', '@syncore-ylx/web', 'dev', '--', '--host', '127.0.0.1'], {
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
