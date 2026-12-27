# Persistent local signing

macOS remembers privacy consent against an app's signing requirement. The ad-hoc signature (`-`) used by the original builds had a designated requirement containing the changing executable hash. Keeping the bundle identifier alone cannot preserve consent across those builds. See [Apple TN3127](https://developer.apple.com/documentation/technotes/tn3127-inside-code-signing-requirements).

For this Mac, the one-time setup is:

```sh
python3 scripts/setup-local-signing.py --install
npm run build:mac
```

Review the setup script before running it. It creates a named, self-signed RSA code-signing certificate and a non-extractable private key in your default user Keychain. Only `/usr/bin/codesign` is added as an allowed key accessor. The certificate is trusted in the **user domain for code signing only**; this does not alter TLS trust, Gatekeeper settings, or the TCC database. macOS may require your password/Touch ID for Keychain trust or key access. Approve these yourself; no password is stored by the script. Temporary private-key material is restricted to your user and removed when setup exits.

The public certificate and signer fingerprint live outside the repository in `~/Library/Application Support/com.antonvice.murmur/signing/`. The private key stays in Keychain. Never regenerate the certificate for routine rebuilds: retain the same key, signer and bundle identifier. The script refuses to replace an existing certificate that needs repair.

On macOS, `npm run build`, `npm run build:mac`, `npm run build:mac:dev`, and `npm run dev` resolve the same pinned certificate fingerprint. `npm run dev` builds and opens the signed Dev bundle; rerun it after edits. A missing/invalid or ambiguous identity stops the build. An environment override may name the pinned certificate but cannot silently rotate it. Disposable ad-hoc bundles require the explicit `--ad-hoc` flag.

Dev keeps the separate `com.antonvice.murmur.dev` bundle identifier and needs its own initial grants, while reusing the release certificate. Raw `tauri dev` and `cargo run` binaries are not the installed signed app and do not inherit its grants. Keep using the signed bundle commands for microphone and keyboard testing.

After switching from ad-hoc signing, replace the stopped `/Applications/Selflayer.app` and refresh its permissions **once**. Confirm the app becomes Ready. To verify persistence, build/install a second changed version with the same certificate, compare `codesign -d -r-` for an identical designated requirement, and check Accessibility/Microphone without refreshing them. Do not call permission persistence verified until this second-build check passes on the actual Mac.

This local identity is not an Apple Developer ID or notarization. Distribution to other Macs still needs recipient testing and, for public release, Apple-issued signing/notarization. Do not distribute the private key or copy local trust settings to recipients. The share archive contains neither.
