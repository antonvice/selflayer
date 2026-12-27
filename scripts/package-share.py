#!/usr/bin/env python3
"""Create and read-back verify an Apple Silicon development ZIP; never include user data."""
from pathlib import Path
import hashlib, json, shutil, subprocess, zipfile
root=Path(__file__).resolve().parents[1]
version=json.loads((root/'package.json').read_text())['version']
app=root/'src-tauri/target/release/bundle/macos/Selflayer.app'
assert app.exists(), 'Run npm run build:mac first'
subprocess.run(['codesign','--verify','--deep','--strict',str(app)],check=True)
folder=root/'dist'/f'Selflayer-{version}-macOS-arm64'
if folder.exists(): shutil.rmtree(folder)
folder.mkdir(parents=True)
subprocess.run(['ditto',str(app),str(folder/'Selflayer.app')],check=True)
shutil.copy2(root/'scripts/Setup Models.command',folder/'Setup Models.command')
(folder/'START-HERE.txt').write_text('''Selflayer — Apple Silicon development build

Requires macOS 14 or newer and an Apple Silicon Mac (M1 or later).
1. Copy Selflayer.app to Applications. Keep one installed copy of this app identity.
2. Open Unsloth Studio, enable its local API and run Setup Models.command.
   Install GLiDE 0.8B and select the local Nemotron speech and chat models in Studio.
3. Open Selflayer. Allow Microphone and Accessibility for /Applications/Selflayer.app.
   Keep the same signer and application identity when updating.
4. Hold Right Command, speak, release to paste. Text cleanup is optional in Settings.
   Hold either Option + Right Command for actions; press Option first.
   If a view cannot take the paste, the pill tells you when the text is on your clipboard.
   Try “Go back to the previous window,” “Find the YouTube tab,”
   “Close the current tab,” or “Find the PDF about the contract.”
   Allow browser Automation for tab commands when macOS asks.
5. Press Command + Space or choose Menu under the waveform. Open UI for shortcuts,
   Workflows for reminders, Harness for profiles and chats, or Engine for models and media.

This build uses a local development certificate. macOS may require approval under
System Settings > Privacy & Security. No code signing certificate is included.
No models, recordings, credentials, local settings or Python environments are
in this archive. Studio manages the model cache.
Close any running copy of Selflayer before rerunning model setup.
Windows/Linux and Intel Mac are not included in this build.

The setup command uses the official Astral uv installer if uv is unavailable:
https://docs.astral.sh/uv/getting-started/installation/
Sources: https://github.com/antonvice/selflayer
''')
for file in ['LICENSE','NOTICE.md']:
 shutil.copy2(root/file,folder/file)
# Retain dependency authors' license texts beside the development binary.
notices=folder/'licenses'
shutil.copytree(root/'licenses',notices)
for manifest in ['src-tauri/Cargo.toml','src-tauri/s1-sidecar/Cargo.toml','src-tauri/nemotron-sidecar/Cargo.toml']:
 metadata=json.loads(subprocess.check_output(['cargo','metadata','--manifest-path',str(root/manifest),'--format-version','1','--locked','--offline','--filter-platform','aarch64-apple-darwin']))
 for package in metadata['packages']:
  source=Path(package['manifest_path']).parent
  files=[p for p in source.iterdir() if p.is_file() and p.name.upper().startswith(('LICENSE','COPYING','NOTICE'))]
  if files:
   target=notices/f"{package['name']}-{package['version']}"
   target.mkdir(exist_ok=True)
   for file in files: shutil.copy2(file,target/file.name)
for checkout in (root/'native/.build/checkouts').iterdir():
 for file in checkout.iterdir():
  if file.is_file() and file.name.upper().startswith(('LICENSE','COPYING','NOTICE')):
   target=notices/checkout.name
   target.mkdir(exist_ok=True)
   shutil.copy2(file,target/file.name)
archive=folder.with_name(folder.name+'.zip')
if archive.exists(): archive.unlink()
subprocess.run(['ditto','-c','-k','--sequesterRsrc','--keepParent',str(folder),str(archive)],check=True)
with zipfile.ZipFile(archive) as z:
 assert z.testzip() is None
 payload=z.read(f'{folder.name}/Selflayer.app/Contents/MacOS/whisperpunk')
 assert hashlib.sha256(payload).digest()==hashlib.sha256((app/'Contents/MacOS/whisperpunk').read_bytes()).digest()
 assert any(n.endswith('/Setup Models.command') for n in z.namelist())
sha=hashlib.sha256(archive.read_bytes()).hexdigest()
archive.with_suffix('.zip.sha256').write_text(f'{sha}  {archive.name}\n')
print(json.dumps({'archive':str(archive),'bytes':archive.stat().st_size,'sha256':sha}))
