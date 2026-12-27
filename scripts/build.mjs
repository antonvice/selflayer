import {execFileSync} from 'node:child_process';
if (process.platform === 'darwin') {
  await import('./build-mac.mjs');
} else {
  execFileSync(process.execPath, ['node_modules/@tauri-apps/cli/tauri.js', 'build'], {stdio:'inherit'});
}
