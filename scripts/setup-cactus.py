#!/usr/bin/env python3
"""Provision frozen Needle3 artifacts; requires the hf CLI, no Python ML runtime."""
import argparse
import hashlib
from pathlib import Path
import subprocess

NEEDLE = 'c7c415a3d1b3d929014bc6e866d51ebb971f7089'
ARTIFACTS = [
    ('Cactus-Compute/needle3', NEEDLE, 'needle3.cact', 'needle3', 'c9d915eca282ed42d1a09b143b592adb4cc6744ffe2d294adf5cfc5548170c38'),
]
VENDOR = [
    ('macos-arm64/libneedle.a', 'a3b9163abe7b4bd52487c4005506cb35c5163bb9b9587af4ae07ed7587de697d'),
    ('macos-arm64/needle.h', '90f347f9dca1199de79967ab199a56e0588bd473fe306051f8d80d146976a324'),
]
def digest(path):
    checksum = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(block)
    return checksum.hexdigest()
def fetch(repo, revision, files, destination):
    subprocess.run(['hf', 'download', repo, *files, '--revision', revision, '--local-dir', str(destination), '--quiet'], check=True)
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vendor', action='store_true', help='Fetch native library/header for building on Apple Silicon')
    parser.add_argument('--check', action='store_true', help='Verify existing files without downloading')
    parser.add_argument('--root', type=Path, default=Path.home()/'Library/Application Support/com.antonvice.murmur/models/cactus')
    args=parser.parse_args()
    for repo, revision, name, folder, sha in ARTIFACTS:
        destination=args.root/folder
        if not args.check and not (destination/name).exists():
            fetch(repo,revision,[name,'LICENSE'],destination)
        if digest(destination/name)!=sha:
            raise SystemExit(f'Checksum mismatch: {destination/name}')
    if args.vendor:
        destination=Path(__file__).resolve().parents[1]/'native/cactus/vendor'
        if not args.check and not all((destination/name).exists() for name,_ in VENDOR):
            fetch('Cactus-Compute/needle3',NEEDLE,[name for name,_ in VENDOR]+['LICENSE'],destination)
        for name,sha in VENDOR:
            if digest(destination/name)!=sha:
                raise SystemExit(f'Checksum mismatch: {destination/name}')
    print('Needle3 artifacts verified. No server needs to be started.')
if __name__=='__main__':
    main()
