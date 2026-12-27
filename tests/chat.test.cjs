const assert = require('node:assert/strict');
const {test} = require('node:test');
require('../web/chat-render.js');

test('code fences preserve code and leave other content as plain text', () => {
  assert.deepEqual(chatView.parts('Fix:\n```python\ndef add(a, b):\n    return a + b\n```\nDone.'), [
    {type:'text', text:'Fix:\n'}, {type:'code',language:'python',text:'def add(a, b):\n    return a + b'}, {type:'text',text:'\nDone.'},
  ]);
});
test('an unfinished streaming code block remains readable', () => {
  assert.deepEqual(chatView.parts('```swift\nlet value = 1'), [{type:'code',language:'swift',text:'let value = 1'}]);
  assert.deepEqual(chatView.parts(''), []);
});
test('an image-only question supplies an instruction without inventing OCR text', () => {
  assert.equal(chatView.context(' Hello ', ''), 'Hello');
  assert.match(chatView.context('', 'data:image/jpeg;base64,example'), /Explain this screenshot/);
  assert.equal(chatView.context('', ''), '');
});
test('model output and code labels cannot insert HTML or execute handlers', async () => {
  const node = tag => ({tag,children:[],append(...children) { this.children.push(...children); },replaceChildren() { this.children = []; }});
  const document = {createElement:node}, target = node('article');
  let copied;
  chatView.render(document, target, '<img src=x onerror=evil()>\n```<script>\n<svg onload=evil()>\n```', text => {copied = text;});
  const prose = target.children[0], box = target.children[1];
  assert.equal(prose.textContent, '<img src=x onerror=evil()>\n');
  assert.equal(box.children[0].children[0].textContent, '<script>');
  assert.equal(box.children[1].children[0].textContent, '<svg onload=evil()>');
  await box.children[0].children[1].onclick();
  assert.equal(copied, '<svg onload=evil()>');
});
