// Resolve aliases to a fingerprint and fail closed instead of changing TCC identity.
export function signingIdentity({configured, requested, available, adHoc = false}) {
  if (adHoc) return '-';
  if (requested === '-') throw new Error('Ad-hoc signing must be explicitly selected with --ad-hoc. It resets macOS permissions.');
  const identities = [...available.matchAll(/([0-9a-f]{40}) "([^"\n]+)"/gi)].map(([,hash,name]) => ({hash:hash.toUpperCase(),name}));
  if (configured !== undefined && !/^[0-9a-f]{40}$/i.test(configured)) throw new Error('Invalid pinned signing identity; repair the local signing configuration.');
  const wanted = requested || configured;
  if (!wanted) throw new Error('Persistent signing is required. Run python3 scripts/setup-local-signing.py --install once, then rebuild.');
  const matches = identities.filter(({hash,name}) => hash === wanted.toUpperCase() || name === wanted);
  if (matches.length !== 1) throw new Error('The signing identity is missing or ambiguous. Refusing to fall back to ad-hoc signing.');
  const hash = matches[0].hash;
  if (configured && configured.toUpperCase() !== hash) throw new Error('Refusing to change the pinned certificate. Release and dev must retain the same signer.');
  return hash;
}
