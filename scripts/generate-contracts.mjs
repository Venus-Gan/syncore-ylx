import {existsSync} from 'node:fs';
import {mkdir, readFile, writeFile} from 'node:fs/promises';
import {spawnSync} from 'node:child_process';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import openapiTS, {astToString, COMMENT_HEADER} from 'openapi-typescript';
import {compileFromFile} from 'json-schema-to-typescript';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const backend = path.join(root, 'apps', 'web', 'backend');
const output = path.join(root, 'packages', 'typescript', 'types');
const openapiPath = path.join(root, 'packages', 'contracts', 'openapi', 'workbench-openapi.json');
const localUv = path.join(root, '.tools', 'uv', 'Scripts', 'uv.exe');
const uv = process.env.UV_BIN ?? (existsSync(localUv) ? localUv : 'uv');

await mkdir(output, {recursive: true});
const exported = spawnSync(uv, ['run', '--no-sync', 'python', 'scripts/export_openapi.py', '--output', openapiPath], {
  cwd: backend,
  stdio: 'inherit',
  env: {...process.env, UV_DEFAULT_INDEX: 'https://pypi.org/simple', UV_CACHE_DIR: process.env.UV_CACHE_DIR ?? path.join(root, 'apps', 'web', 'backend', '.venv', 'uv-cache')},
});
if (exported.status !== 0) process.exit(exported.status ?? 1);

const apiTypes = COMMENT_HEADER + astToString(await openapiTS(await readFile(openapiPath, 'utf8'), {
  exportType: true,
  immutable: true,
}));
await writeFile(path.join(output, 'workbench-api.ts'), apiTypes, 'utf8');
const eventTypes = await compileFromFile(
  path.join(root, 'packages', 'contracts', 'workbench', 'run-event.schema.json'),
  'WorkbenchRunEvent',
  {additionalProperties: false, bannerComment: ''},
);
await writeFile(path.join(output, 'workbench-events.ts'), eventTypes, 'utf8');
await writeFile(
  path.join(output, 'index.ts'),
  "export * from './workbench-api';\nexport * from './workbench-events';\n",
  'utf8',
);
console.log('OpenAPI、SSE TypeScript 产物已生成');
