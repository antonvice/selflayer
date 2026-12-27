'use strict';
// Index JSON scalar tokens so a field edit preserves the rest of the Markdown file byte for byte.
function personaDocument(source) {
  // A Markdown heading keeps free-form directions readable in Hermes and in a text editor.
  const heading = '## Response instructions\n';
  const divider = '\n\n---\n\n';
  const endGuide = source.startsWith(heading) ? source.lastIndexOf(divider) : -1;
  const offset = endGuide < 0 ? 0 : endGuide + divider.length;
  const prefix = /^(?:\uFEFF)?(?:[ \t]*#[^\r\n]*\r?\n|\s)*?(?:```(?:json)?[^\S\r\n]*\r?\n)?\s*(?=\{)/i.exec(source.slice(offset));
  if (!prefix) return null;
  const lex = /"(?:\\[\s\S]|[^"\\])*"|[{}\[\],:]|[^\s{}\[\],:"]+/g;
  lex.lastIndex = offset + prefix[0].length;
  const take = () => {
    const match = lex.exec(source);
    if (!match) throw new Error('Incomplete JSON');
    return match;
  };
  function node(token) {
    const start=token.index, kind=token[0];
    if(kind!=='{' && kind!=='[') return {start,end:lex.lastIndex,value:JSON.parse(kind)};
    const children=[], object=kind==='{', close=object?'}':']';
    let next=take();
    while(next[0]!==close){
      let key=String(children.length+1);
      if(object){key=JSON.parse(next[0]);take();next=take();}
      children.push([key,node(next)]);
      next=take();
      if(next[0]===',')next=take();
    }
    return {start,end:lex.lastIndex,children,object};
  }
  try{
    const root=node(take());
    const suffix=source.slice(root.end).trimStart();
    if(prefix[0].includes('```')?!/^```(?:\s|$)/.test(suffix):suffix.length>0)return null;
    JSON.parse(source.slice(root.start,root.end));
    root.directions = { start: 0, end: offset, value: offset ? source.slice(heading.length, endGuide) : '' };
    return root;
  }catch{return null;}
}

function makeSoulEditor(onEdit) {
  const el = id => document.getElementById(id);
  const source = el('soul-text'), groups = el('soul-section'), form = el('soul-fields');
  const mode = el('soul-mode'), navigation = el('soul-navigation'), sourceLabel = el('soul-source-label');
  const titles = {
    linguistics: 'Communication', psychology: 'Personality', motivations: 'Goals & values',
    physicality: 'Appearance', names: 'Name', bio: 'Biography', text_style: 'Writing style',
    neural_matrix: 'Personality traits', formality_level: 'Formality', verbosity_level: 'Reply length'
  };
  const title = key => titles[key] || key.replaceAll('_', ' ').replace(/^./, c => c.toUpperCase());
  const element = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  let instructions = '', original = '', root, structured = false, topic = '', edits = new Map();
  function value() {
    if (!structured) return source.value;
    let result = original;
    for (const [field, text] of [...edits].sort(([a], [b]) => b.start - a.start)) {
      result = result.slice(0, field.start) + text + result.slice(field.end);
    }
    return result;
  }
  function card(heading) {
    const section = element('section', 'soul-card');
    const grid = element('div', 'soul-grid');
    section.append(element('h3', '', heading), grid);
    form.append(section);
    return grid;
  }
  function fieldAt(path) {
    return path.split('.').reduce((node, key) => node?.children?.find(([k]) => k === key)?.[1], root);
  }
  function stringList(field) {
    return field.children && !field.object && field.children.length > 0 &&
      field.children.every(([, item]) => typeof item.value === 'string' && item.value !== '' && !item.value.includes('\n'));
  }
  function control(key, field) {
    const lines = stringList(field);
    const initial = lines ? field.children.map(([, item]) => item.value) : field.value;
    const current = edits.has(field) ? JSON.parse(edits.get(field)) : initial;
    const endpoints = { formality_level: ['Casual', 'Formal'], verbosity_level: ['Brief', 'Detailed'] }[key];
    const scale = endpoints && typeof initial === 'number' && initial >= 0 && initial <= 1;
    const multiline = lines || (typeof initial === 'string' && (initial.length > 62 || initial.includes('\n')));
    const label = element('label', multiline ? 'soul-field wide' : 'soul-field');
    const name = title(key);
    label.append(element('span', 'soul-label', name));
    const input = element(multiline ? 'textarea' : 'input');
    input.setAttribute('aria-label', name);
    if (typeof initial === 'boolean') {
      input.type = 'checkbox';
      input.checked = current;
    } else {
      if (typeof initial === 'number') {
        input.type = scale ? 'range' : 'number';
        input.step = scale ? '0.01' : 'any';
        input.required = !scale;
        if (scale) { input.min = '0'; input.max = '1'; }
      }
      input.value = lines ? current.join('\n') : String(current ?? '');
      if (multiline) input.rows = lines ? Math.min(5, Math.max(2, current.length)) : 3;
      if (initial === null) { input.readOnly = true; input.placeholder = 'Unset'; }
    }
    label.append(input);
    if (scale) {
      const hints = element('div', 'soul-scale');
      hints.append(...endpoints.map(text => element('span', '', text)));
      label.append(hints);
    }
    if (lines) input.title = 'One entry per line';
    input.oninput = () => {
      if (!input.validity.valid) { onEdit(); return; }
      let next = input.value;
      if (lines) next = next.split('\n').filter(Boolean);
      else if (typeof initial === 'boolean') next = input.checked;
      else if (typeof initial === 'number') next = input.valueAsNumber;
      if (JSON.stringify(next) === JSON.stringify(initial)) edits.delete(field);
      else edits.set(field, JSON.stringify(next));
      onEdit();
    };
    return label;
  }
  function showTopic(key, field, parents = []) {
    if (!field.children || stringList(field)) { card(title(key)).append(control(key, field)); return; }
    const children = field.children.filter(([name]) => !name.startsWith('@'));
    const leaves = children.filter(([, node]) => !node.children || stringList(node));
    const path = [...parents, title(key)];
    if (leaves.length) card(path.join(' / ')).append(...leaves.map(([name, node]) => control(name, node)));
    for (const [name, node] of children) {
      if (node.children && !stringList(node)) showTopic(name, node, parents.length || leaves.length ? path : []);
    }
  }
  function overview() {
    const grid = card('Response instructions');
    const input = element('textarea', 'soul-directions');
    input.setAttribute('aria-label', 'Response instructions');
    input.placeholder = 'Give the answer first. Use a short example when explaining code.';
    input.rows = 3;
    const directions = root.directions;
    input.value = instructions;
    input.oninput = () => {
      instructions = input.value;
      if (input.value === directions.value) edits.delete(directions);
      else edits.set(directions, input.value.trim() ? '## Response instructions\n' + input.value + '\n\n---\n\n' : '');
      onEdit();
    };
    grid.append(input);
    const fields = [
      ['nickname', fieldAt('identity.names.nickname') || fieldAt('identity.nickname')],
      ['use_contractions', fieldAt('linguistics.syntax.use_contractions')],
      ['formality_level', fieldAt('linguistics.text_style.formality_level')],
      ['verbosity_level', fieldAt('linguistics.text_style.verbosity_level')]
    ].filter(([, field]) => field && !field.children);
    if (fields.length) card('Everyday voice').append(...fields.map(([key, field]) => control(key, field)));
  }
  function draw() {
    form.replaceChildren();
    if (!topic) overview();
    else showTopic(topic, root.children.find(([key]) => key === topic)[1]);
    if (!form.childElementCount) form.append(element('p', 'soul-empty', 'This section contains file metadata. Open Source to edit it.'));
  }
  function set(text, asFields = true) {
    original = text;
    source.value = text;
    edits = new Map();
    root = personaDocument(text);
    instructions = root?.directions.value || '';
    structured = Boolean(root && asFields);
    navigation.hidden = form.hidden = !structured;
    source.hidden = sourceLabel.hidden = structured;
    sourceLabel.textContent = root ? 'Markdown source' : 'Response instructions';
    source.classList.toggle('raw', Boolean(root));
    source.spellcheck = !root;
    mode.hidden = !root;
    mode.textContent = structured ? 'Source' : 'Guided editor';
    mode.title = structured ? 'Edit SOUL.md directly' : 'Edit personality and voice';
    if (!structured) { form.replaceChildren(); return; }
    const topics = root.children.filter(([key, node]) => !key.startsWith('@') && node.children);
    if (!topics.some(([key]) => key === topic)) topic = '';
    groups.replaceChildren(new Option('Essentials', ''), ...topics.map(([key]) => new Option(title(key), key)));
    groups.value = topic;
    draw();
  }
  groups.onchange = () => {
    if (form.querySelector(':invalid')) {
      groups.value = topic;
      form.querySelector(':invalid').reportValidity();
      return;
    }
    topic = groups.value;
    draw();
  };
  mode.onclick = () => {
    const invalid = form.querySelector(':invalid');
    if (structured && invalid) { invalid.reportValidity(); return; }
    if (!structured && !personaDocument(source.value)) { source.focus(); return; }
    set(value(), !structured);
    onEdit();
  };
  source.oninput = onEdit;
  return {set, value, valid: () => !structured || !form.querySelector(':invalid')};
}
