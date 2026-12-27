// Modifier flags also matter: synthesized events and some keyboards omit a
// separate keydown for the modifier itself.
globalThis.hotkeyParts = event => {
  const parts = new Set();
  if (event.ctrlKey) parts.add('ctrl');
  if (event.altKey && !event.code.startsWith('Alt')) parts.add('alt');
  if (event.shiftKey) parts.add('shift');
  if (event.metaKey && !event.code.startsWith('Meta')) parts.add('cmd');
  parts.add(({MetaRight:'cmd_right',MetaLeft:'cmd_left',ControlLeft:'ctrl',ControlRight:'ctrl',AltLeft:'alt_left',AltRight:'alt_right',ShiftLeft:'shift',ShiftRight:'shift',Space:'space'})[event.code] || event.code.replace(/^Key|^Digit/,'').toLowerCase());
  return [...parts];
};

globalThis.mergeHotkeyParts = (combination, event) => {
  for (const key of hotkeyParts(event)) {
    if (['cmd','alt'].includes(key) && [...combination].some(k => k.startsWith(key + '_'))) continue;
    if (key.startsWith('cmd_')) combination.delete('cmd');
    if (key.startsWith('alt_')) combination.delete('alt');
    combination.add(key);
  }
};

const keyLabels = {cmd_right:'Right ⌘', cmd_left:'Left ⌘', ctrl:'⌃', shift:'⇧', alt:'⌥', alt_right:'Right ⌥', alt_left:'Left ⌥', space:'Space', cmd:'⌘'};
globalThis.shortcutName = value => value.split('+').map(key => keyLabels[key] || key.toUpperCase()).join(' + ');

globalThis.renderCaptureKeys = shortcuts => {
  for (const [kind, shortcut] of Object.entries(shortcuts)) {
    const label = document.getElementById(`capture-key-${kind}`);
    const text = shortcutName(shortcut);
    if (label.textContent !== text) label.textContent = text;
  }
};
