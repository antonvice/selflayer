// Deliberately small: fenced code + plain prose, no HTML or remote assets.
(function(root) {
  function parts(text) {
    const result = [], pattern = /```([^\n`]*)\n([\s\S]*?)(?:```|$)/g;
    let start = 0, match;
    while ((match = pattern.exec(text))) {
      if (match.index > start) result.push({type:'text', text:text.slice(start, match.index)});
      result.push({type:'code', language:match[1].trim().slice(0, 30), text:match[2].replace(/\n$/, '')});
      start = pattern.lastIndex;
    }
    if (start < text.length) result.push({type:'text', text:text.slice(start)});
    return result;
  }
  function context(question, image) {
    return question.trim() || (image ? 'Explain this screenshot and help me with any code or error shown. Be concise.' : '');
  }
  const rendered = new WeakMap();
  const aliases = new Map(Object.entries({'c++':'cpp',js:'javascript',ts:'typescript',py:'python',sh:'bash',shell:'bash',cs:'csharp'}));
  function createBlock(document, type, copy) {
    const element = document.createElement('div');
    element.className = type === 'text' ? 'prose' : 'code';
    const block = {element, type};
    if (type === 'code') {
      const bar = document.createElement('div'), pre = document.createElement('pre');
      bar.className = 'code-bar';
      block.label = document.createElement('span');
      block.code = document.createElement('code');
      block.button = document.createElement('button');
      block.button.type = 'button'; block.button.title = 'Copy code';
      block.button.onclick = async () => {
        const source = block.text;
        try { await copy(source); if (source === block.text) block.button.textContent = 'Copied'; }
        catch { if (source === block.text) block.button.textContent = 'Copy failed'; }
      };
      bar.append(block.label, block.button); pre.append(block.code); element.append(bar, pre);
    }
    rendered.set(element, block);
    return block;
  }
  function render(document, target, text, copy) {
    const segments = parts(text);
    for (const [index, part] of segments.entries()) {
      const existing = target.children[index];
      let block = rendered.get(existing);
      if (block?.type !== part.type) {
        block = createBlock(document, part.type, copy);
        if (existing) target.replaceChild(block.element, existing);
        else target.append(block.element);
      }
      if (block.text === part.text && block.language === part.language) continue;
      block.text = part.text; block.language = part.language;
      if (part.type === 'text') {
        block.element.textContent = part.text;
      } else {
        block.button.textContent = 'Copy';
        block.label.textContent = part.language || 'code';
        const raw = part.language.toLowerCase(), language = aliases.get(raw) || raw;
        const grammar = root.Prism?.languages;
        if (grammar && Object.hasOwn(grammar, language) && typeof grammar[language] === 'object')
          block.code.innerHTML = root.Prism.highlight(part.text, grammar[language], language);
        else block.code.textContent = part.text;
      }
    }
    while (target.children.length > segments.length) target.removeChild(target.lastElementChild);
  }
  root.chatView = {parts, context, render};
})(typeof globalThis === 'undefined' ? window : globalThis);
