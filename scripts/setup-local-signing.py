#!/usr/bin/env python3
"""One-time, user-approved local code-signing identity; never an Apple distribution identity."""
import argparse, json, os, re, shutil, ssl, subprocess, sys, tempfile
from pathlib import Path

NAME = 'Whisperpunk Local Development'
ROOT = Path.home() / 'Library/Application Support/com.antonvice.murmur/signing'

def run(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT)

def identity():
    matches = re.findall(r'([0-9A-F]{40}) "' + re.escape(NAME) + r'"', run('security', 'find-identity', '-v', '-p', 'codesigning'))
    if len(matches) > 1:
        raise RuntimeError('Several signing identities have this name; resolve duplicates in Keychain Access.')
    return matches[0] if matches else None

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true', help='Create/import a private key and grant this certificate user-domain code-signing trust only.')
    args = parser.parse_args()
    if sys.platform != 'darwin':
        parser.error('macOS only')
    if not args.install:
        parser.error('Review docs/macos-signing.md, then use --install to authorize Keychain setup.')
    ROOT.mkdir(parents=True, exist_ok=True)
    fingerprint = identity()
    if fingerprint is None:
        # Never replace an existing key: rotation would invalidate permission continuity.
        existing = subprocess.run(['security', 'find-certificate', '-c', NAME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        keychain = run('security', 'default-keychain', '-d', 'user').strip().strip('"')
        public = ROOT / 'certificate.pem'
        if existing.returncode == 0:
            pem = run('security', 'find-certificate', '-c', NAME, '-p')
            if not public.exists() or ssl.PEM_cert_to_DER_cert(pem) != ssl.PEM_cert_to_DER_cert(public.read_text()):
                raise RuntimeError('An unknown existing certificate has this name. Inspect it in Keychain Access; setup will not replace or trust it.')
        else:
            openssl = shutil.which('openssl')
            if not openssl:
                raise RuntimeError('OpenSSL is required.')
            with tempfile.TemporaryDirectory(prefix='whisperpunk-signing-') as temporary:
                work = Path(temporary)
                os.chmod(work, 0o700)
                config = work / 'certificate.cnf'
                config.write_text('[req]\nprompt=no\ndistinguished_name=subject\nx509_extensions=extensions\n[subject]\nCN=' + NAME + '\n[extensions]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=critical,codeSigning\n')
                key, cert = work / 'private.pem', work / 'certificate.pem'
                legacy_key = work / 'private-rsa.pem'
                previous = os.umask(0o077)
                try:
                    run(openssl, 'req', '-new', '-x509', '-newkey', 'rsa:2048', '-nodes', '-sha256', '-days', '3650', '-config', str(config), '-keyout', str(key), '-out', str(cert))
                    # OpenSSL 3 writes PKCS#8; security import's openssl/priv
                    # reader needs the traditional PKCS#1 RSA representation.
                    run(openssl, 'rsa', '-in', str(key), '-traditional', '-out', str(legacy_key))
                finally:
                    os.umask(previous)
                run('security', 'import', str(legacy_key), '-k', keychain, '-f', 'openssl', '-t', 'priv', '-x', '-T', '/usr/bin/codesign')
                run('security', 'import', str(cert), '-k', keychain, '-t', 'cert')
                shutil.copy2(cert, public)
        # User domain; codeSign policy only. No TLS or system-wide trust changes.
        print('macOS may ask you to approve code-signing trust in your login Keychain.', flush=True)
        run('security', 'add-trusted-cert', '-r', 'trustRoot', '-p', 'codeSign', '-k', keychain, str(public))
        fingerprint = identity()
        if not fingerprint:
            raise RuntimeError('Keychain does not report a valid signing identity. Inspect the certificate/key before retrying.')
    (ROOT / 'identity.json').write_text(json.dumps({'name': NAME, 'identity': fingerprint}, indent=2) + '\n')
    print('Local signing is configured. Reuse this key; it is not included in Git or share archives.')
    print('Switching from ad-hoc signing requires one final permission refresh. Later builds must retain the same designated requirement.')

if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError) as error:
        print(error.output.strip() if isinstance(error, subprocess.CalledProcessError) and error.output else str(error), file=sys.stderr)
        sys.exit(1)
