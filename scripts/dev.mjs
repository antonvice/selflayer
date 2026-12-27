import {execFileSync} from 'node:child_process';
const args = process.platform === 'darwin'
  ? ['scripts/build-mac.mjs', '--debug', '--run']
  : ['node_modules/@tauri-apps/cli/tauri.js', 'dev', '--config', 'src-tauri/tauri.dev.conf.json'];
execFileSync(process.execPath, args, {stdio:'inherit'});
