import {existsSync} from 'node:fs';
import {spawn} from 'node:child_process';
import path from 'node:path';

const localPnpm = path.resolve('../../.tools/pnpm/node_modules/pnpm/bin/pnpm.mjs');
const command = existsSync(localPnpm) ? process.execPath : 'pnpm';
const args = existsSync(localPnpm)
  ? [localPnpm, '--filter', '@syncore-ylx/web', 'dev', '--', '--host', '127.0.0.1']
  : ['--filter', '@syncore-ylx/web', 'dev', '--', '--host', '127.0.0.1'];
const child = spawn(command, args, {stdio: 'inherit', shell: false});
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => {
    child.kill(signal);
    setTimeout(() => process.exit(0), 500).unref();
  });
}
child.on('exit', code => process.exit(code ?? 0));
