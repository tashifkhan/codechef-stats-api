// Runs the real playground page and script on a small stub DOM, and prints what happened.
// Byte-identical in every stats API repository. tests/docs_playground.py calls it.
'use strict';

const VOID = new Set(['meta', 'link', 'input', 'br', 'img', 'source']);
const ENTITIES = {amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'", '#x27': "'", times: '\u00d7', rsaquo: '\u203a', middot: '\u00b7'};
const decode = (s) => s.replace(/&([#\w]+);/g, (all, name) => (name in ENTITIES ? ENTITIES[name] : all));

class Text {
  constructor(text) { this.text = text; this.parent = null; }
  get textContent() { return this.text; }
}

class Element {
  constructor(tag, attrs = {}) {
    Object.assign(this, {tag, attrs, childNodes: [], parent: null, listeners: {}, style: {}, offsetWidth: 0});
    const el = this;
    this.classList = {
      list: () => (el.attrs.class || '').split(/\s+/).filter(Boolean),
      contains(name) { return this.list().includes(name); },
      add(...names) { el.attrs.class = [...new Set([...this.list(), ...names])].join(' '); },
      remove(...names) { el.attrs.class = this.list().filter((n) => !names.includes(n)).join(' '); },
      toggle(name, on = !this.contains(name)) { if (on) this.add(name); else this.remove(name); return on; },
    };
  }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  hasAttribute(name) { return name in this.attrs; }
  get className() { return this.attrs.class || ''; }
  set className(value) { this.attrs.class = value; }
  get hidden() { return 'hidden' in this.attrs; }
  set hidden(on) { if (on) this.attrs.hidden = ''; else delete this.attrs.hidden; }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get selectedOptions() { return this.querySelectorAll('option').filter((o) => o === this.selected); }
  get value() {
    if (this.tag === 'select') return this.selected ? this.selected.getAttribute('value') : '';
    return this.typed === undefined ? this.attrs.value || '' : this.typed;
  }
  set value(value) {
    if (this.tag === 'select') this.selected = this.querySelectorAll('option').find((o) => o.attrs.value === value);
    else this.typed = value;
  }
  get textContent() { return this.childNodes.map((n) => n.textContent).join(''); }
  set textContent(text) { this.clear(); if (text) this.append(new Text(text)); }
  get innerHTML() { return this.html || ''; }
  set innerHTML(html) { this.html = html; this.clear(); this.insertAdjacentHTML('beforeend', html); }
  insertAdjacentHTML(where, html) { parse(html, this); }
  clear() { for (const node of this.childNodes) node.parent = null; this.childNodes = []; }
  append(node) { node.parent = this; this.childNodes.push(node); }
  removeChild(node) { this.childNodes.splice(this.childNodes.indexOf(node), 1); node.parent = null; }
  insertBefore(node, before) {
    if (node.parent) node.parent.removeChild(node);
    node.parent = this;
    this.childNodes.splice(before ? this.childNodes.indexOf(before) : this.childNodes.length, 0, node);
  }
  contains(node) { for (; node; node = node.parent) if (node === this) return true; return false; }
  addEventListener(type, listener) { (this.listeners[type] ||= []).push(listener); }
  fire(type) {
    for (const listener of this.listeners[type] || []) listener({currentTarget: this, target: this, preventDefault() {}, stopPropagation() {}});
  }
  focus() { document.activeElement = this; }
  *descendants() { for (const n of this.childNodes) if (n instanceof Element) { yield n; yield* n.descendants(); } }
  matches(simple) {
    const not = simple.match(/:not\((.*)\)$/);
    if (not && this.matches(not[1])) return false;
    const plain = not ? simple.slice(0, not.index) : simple;
    const parts = plain.match(/[.#]?[\w-]+|\[[^\]]+\]/g) || [];
    if (parts.join('') !== plain) throw new Error('unsupported selector ' + simple);
    return parts.every((part) => {
      if (part[0] === '.') return this.classList.contains(part.slice(1));
      if (part[0] === '#') return this.attrs.id === part.slice(1);
      if (part[0] === '[') {
        const [, name, value] = part.match(/^\[([\w-]+)(?:="?([^"\]]*)"?)?\]$/);
        return name in this.attrs && (value === undefined || this.attrs[name] === value);
      }
      return this.tag === part;
    });
  }
  querySelectorAll(selector) {
    return [...this.descendants()].filter((el) => selector.split(',').some((one) => {
      const steps = one.trim().split(/\s+/);
      if (!el.matches(steps.pop())) return false;
      for (let up = el.parent; up && steps.length; up = up.parent) if (up.matches(steps[steps.length - 1])) steps.pop();
      return !steps.length;
    }));
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

function parse(html, root) {
  let at = root;
  for (const [, close, tag, rest, text] of html.matchAll(/<(\/?)([a-zA-Z][\w-]*)((?:"[^"]*"|'[^']*'|[^>"'])*)>|([^<]+)/g)) {
    if (text !== undefined) { at.append(new Text(decode(text))); continue; }
    if (close) { while (at !== root && at.tag !== tag) at = at.parent; if (at !== root) at = at.parent; continue; }
    const attrs = {};
    for (const [, name, a, b] of rest.matchAll(/([\w:-]+)(?:=(?:"([^"]*)"|'([^']*)'))?/g)) attrs[name] = decode(a ?? b ?? '');
    const el = new Element(tag, attrs);
    at.append(el);
    if (tag === 'option') {
      let select = at;
      while (select && select.tag !== 'select') select = select.parent;
      if (select && (!select.selected || 'selected' in attrs)) select.selected = el;
    }
    if (!VOID.has(tag) && !rest.endsWith('/')) at = el;
  }
}

const {html, script, scenario, storage, host} = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const document = new Element('document');
parse(html, document);
document.getElementById = (id) => document.querySelector('#' + id);

const blocked = () => { throw new Error('storage is blocked'); };
const saved = {};
const stores = {
  works: {getItem: (k) => (k in saved ? saved[k] : null), setItem: (k, v) => { saved[k] = v; }},
  readonly: {getItem: () => null, setItem: blocked},
  odd: {getItem: () => '{"not":"a list"}', setItem: () => {}},
};
const calls = [];
const env = {
  document,
  AbortController,
  Blob,
  URL: {createObjectURL: () => 'blob:card'},
  navigator: {clipboard: {writeText: async () => {}}},
  performance,
  setTimeout: () => 0,
  // Replies arrive only when a scenario sends them, even after an abort. That is the worst case.
  fetch: (url, options = {}) => new Promise((resolve) => {
    calls.push({
      url,
      aborted: () => !!options.signal && options.signal.aborted,
      reply: (text) => resolve({ok: true, status: 200, headers: {get: () => 'application/json'}, text: async () => JSON.stringify({data: {who: text}})}),
    });
  }),
};
// "denied" fails on any use of localStorage, as a browser does when site data is blocked.
Object.defineProperty(env, 'localStorage', {enumerable: true, get: storage === 'denied' ? blocked : () => stores[storage]});

const find = (selector) => document.querySelector(selector);
const settle = () => new Promise((resolve) => setImmediate(resolve));
const type = (name) => { find('.pg-input').value = name; };
const runAll = () => find('.pg-form').fire('submit');
const run = (row) => row.querySelector('.pg-run-btn').fire('click');
const rows = () => document.querySelectorAll('.pg-canonical-list .ep:not([data-solo])');
const output = (row) => row.querySelector('.ep-body').textContent;
const running = () => find('.pg-runall').textContent.startsWith('Running');
const urls = (from = 0) => calls.slice(from).map((c) => c.url);
const chooseHost = (choice) => {
  const select = find('#pg-host');
  if (!select) return;
  select.selected = select.querySelectorAll('option').find((o) =>
    choice.custom ? /^Other/.test(o.textContent) : o.attrs.value === choice.key && !/^Other/.test(o.textContent));
  select.fire('change');
};

const scenarios = {
  async run_all() {
    type('bob');
    runAll();
    const sent = urls();
    runAll();
    const repeated = calls.length - sent.length;
    const before = running();
    calls.forEach((c) => c.reply('BOB'));
    await settle();
    return {sent, repeated, before, after: running(), painted: rows().filter((r) => output(r).includes('BOB')).length};
  },
  async run_all_replaces_a_single_run() {
    const [row, other] = rows();
    type('alice');
    run(row);
    type('bob');
    runAll();
    const alice = calls[0];
    const sent = urls(1);
    calls.slice(1).filter((c) => c.url !== sent[0]).forEach((c) => c.reply('BOB'));
    alice.reply('ALICE');
    await settle();
    const early = {running: running(), alice: output(row).includes('ALICE'), other: output(other).includes('BOB')};
    calls[1].reply('BOB');
    await settle();
    return {sent, aborted: alice.aborted(), early, running: running(), text: output(row)};
  },
  async run_all_replaces_run_all() {
    type('alice');
    runAll();
    const count = calls.length;
    type('bob');
    runAll();
    const sent = urls(count);
    calls.slice(0, count).forEach((c) => c.reply('ALICE'));
    await settle();
    const early = running();
    const mixed = rows().filter((r) => output(r).includes('ALICE')).length;
    calls.slice(count).reverse().forEach((c) => c.reply('BOB'));
    await settle();
    return {sent, aborted: calls.slice(0, count).every((c) => c.aborted()), early, mixed, running: running(), painted: rows().filter((r) => output(r).includes('BOB')).length};
  },
  // Run all for Alice, one row for Bob, then Run all for Alice before the first ends.
  async run_all_takes_back_a_row() {
    const row = rows()[0];
    const results = {};
    for (const when of ['pending', 'answered']) {
      const start = calls.length;
      type('alice');
      runAll();
      const batch = urls(start);
      type('bob');
      run(row);
      const bob = calls[calls.length - 1];
      if (when === 'answered') { bob.reply('BOB'); await settle(); }
      const next = calls.length;
      type('alice');
      runAll();
      const sent = urls(next);
      bob.reply('BOB');
      calls.slice(start).filter((c) => c !== bob).forEach((c) => c.reply('ALICE'));
      await settle();
      results[when] = {again: sent.length === 1 && sent[0] === batch[0], running: running(), alice: rows().filter((r) => output(r).includes('ALICE')).length, bob: rows().filter((r) => output(r).includes('BOB')).length};
    }
    return results;
  },
  async single_run() {
    const row = find('.ep[data-svg]');
    const results = {};
    const swap = async (name, change) => {
      const start = calls.length;
      run(row);
      run(row);
      const same = calls.length - start;
      change();
      run(row);
      const [old, next] = calls.slice(start);
      if (!next) { results[name] = {same, replaced: false}; return; }
      next.reply('NEW');
      await settle();
      old.reply('OLD');
      await settle();
      results[name] = {same, replaced: old.url !== next.url && old.aborted(), text: output(row), busy: row.classList.contains('busy')};
    };
    type('alice');
    await swap('name', () => type('bob'));
    await swap('parameter', () => { row.querySelector('[data-q="theme"]').value = 'light'; });
    if (find('#pg-host')) await swap('host', () => {
      chooseHost({custom: true});
      find('#pg-baseurl').value = 'https://git.example.org';
    });
    return results;
  },
  async stale_row_is_cancelled() {
    const row = find('.ep[data-solo]');
    row.querySelectorAll('.pg-p').forEach((field) => { field.value = 'repo'; });
    type('alice');
    run(row);
    type('bob');
    runAll();
    calls[0].reply('ALICE');
    await settle();
    return {aborted: calls[0].aborted(), text: output(row), busy: row.classList.contains('busy')};
  },
  async one_request() {
    type('bob');
    if (host.custom) find('#pg-baseurl').value = 'https://git.example.org';
    run(rows()[0]);
    return {sent: urls(), addressHidden: find('#pg-bu-wrap').hidden};
  },
};

(async () => {
  require('vm').runInNewContext(script, env);
  if (host) chooseHost(host);
  process.stdout.write(JSON.stringify(await scenarios[scenario]()));
})();
