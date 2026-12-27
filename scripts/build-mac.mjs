import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join, resolve } from 'node:path';
import { signingIdentity } from './mac-signing.mjs';

if (process.platform !== 'darwin') throw new Error('Use this build command on macOS.');
const identityFile = join(homedir(), 'Library/Application Support/com.antonvice.murmur/signing/identity.json');
const identity = signingIdentity({
  configured: existsSync(identityFile) ? JSON.parse(readFileSync(identityFile, 'utf8')).identity : undefined,
  requested: process.env.APPLE_SIGNING_IDENTITY,
  available: execFileSync('security', ['find-identity', '-v', '-p', 'codesigning'], { encoding: 'utf8' }),
  adHoc: process.argv.includes('--ad-hoc'),
});
console.log(identity === '-' ? 'Explicit ad-hoc build: macOS permissions can reset.' : `Using persistent code-signing identity: ${identity}`);
execFileSync(process.execPath, ['scripts/build-native.mjs'], { stdio: 'inherit' });
const debug = process.argv.includes('--debug');
const config = debug ? JSON.parse(readFileSync('src-tauri/tauri.dev.conf.json', 'utf8')) : {};
config.bundle = { macOS: { signingIdentity: identity } };
execFileSync(process.execPath, ['node_modules/@tauri-apps/cli/tauri.js', 'build', '--bundles', 'app', ...(debug ? ['--debug'] : []), '--config', JSON.stringify(config)], { stdio: 'inherit' });
const app = `src-tauri/target/${debug ? 'debug' : 'release'}/bundle/macos/${debug ? 'Selflayer Dev' : 'Selflayer'}.app`;
execFileSync('codesign', ['--verify', '--deep', '--strict', app], { stdio: 'inherit' });
execFileSync('codesign', ['-d', '-r-', app], { stdio: 'inherit' });
if (process.argv.includes('--run')) execFileSync('open', ['-a', resolve(app)], { stdio: 'inherit' });
