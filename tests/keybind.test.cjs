const assert = require('node:assert/strict');
const {test} = require('node:test');
require('../web/keybind.js');
test('modifier flag survives a missing modifier keydown', () => {
  assert.deepEqual(hotkeyParts({code:'Space',shiftKey:true}), ['shift','space']);
});
test('right command remains side specific', () => {
  assert.deepEqual(hotkeyParts({code:'MetaRight',metaKey:true}), ['cmd_right']);
});
test('multiple modifiers form one shortcut', () => {
  assert.deepEqual(hotkeyParts({code:'KeyD',ctrlKey:true,altKey:true}), ['ctrl','alt','d']);
});
test('a modifier key is not duplicated', () => {
  assert.deepEqual(hotkeyParts({code:'ShiftLeft',shiftKey:true}), ['shift']);
});
test('right Option plus right Command stays side specific', () => {
  const keys = new Set();
  mergeHotkeyParts(keys, {code:'AltRight',altKey:true});
  mergeHotkeyParts(keys, {code:'MetaRight',altKey:true,metaKey:true});
  assert.deepEqual([...keys], ['alt_right','cmd_right']);
});
test('left Option capture preserves its physical side', () => {
  const keys = new Set();
  mergeHotkeyParts(keys, {code:'AltLeft',altKey:true});
  mergeHotkeyParts(keys, {code:'MetaRight',altKey:true,metaKey:true});
  assert.deepEqual([...keys], ['alt_left','cmd_right']);
});
