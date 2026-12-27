const assert = require('node:assert/strict');
const {test} = require('node:test');
const load = import('../scripts/mac-signing.mjs');
const first = 'A'.repeat(40), second = 'B'.repeat(40);
const available = `1) ${first} "Whisperpunk Local Development"\n2) ${second} "Other signer"\n2 valid identities found`;
test('release and dev resolve the same pinned certificate and accepted name alias', async () => {
  const {signingIdentity} = await load;
  assert.equal(signingIdentity({configured:first,available}), first);
  assert.equal(signingIdentity({configured:first,requested:'Whisperpunk Local Development',available}), first);
  assert.equal(signingIdentity({configured:first.toLowerCase(),available}), first);
});
test('missing identity never silently becomes an ad-hoc build', async () => {
  const {signingIdentity} = await load;
  assert.throws(() => signingIdentity({available}), /Persistent signing is required/);
  assert.throws(() => signingIdentity({configured:first,available:''}), /missing or ambiguous/);
  assert.throws(() => signingIdentity({requested:'-',available}), /explicitly selected/);
  assert.throws(() => signingIdentity({configured:'invalid',available}), /Invalid pinned/);
});
test('an environment override cannot accidentally rotate the pinned signer', async () => {
  const {signingIdentity} = await load;
  assert.throws(() => signingIdentity({configured:first,requested:second,available}), /Refusing to change/);
  assert.throws(() => signingIdentity({requested:'Other',available}), /missing or ambiguous/);
  assert.throws(() => signingIdentity({requested:'Whisperpunk Local Development',available:available+`\n3) ${second} "Whisperpunk Local Development"`}), /missing or ambiguous/);
});
test('a disposable ad-hoc bundle requires the explicit build flag', async () => {
  const {signingIdentity} = await load;
  assert.equal(signingIdentity({available,adHoc:true}), '-');
});
