/* The small piece of a browser that the pages use, for explorer_page_cases.js and plume_page_cases.js: elements with text,
   attributes and events, and no layout. */
'use strict';

const seen = { scrolled: 0,                                          // how often the page moved something into view
  focused: null };                                                   // what has the keyboard

class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  remove() { for (let e = seen.focused; e; e = e.parentNode) if (e === this) seen.focused = null;     // also when it is put back at once
    if (this.parentNode) this.parentNode.childNodes = this.parentNode.childNodes.filter(c => c !== this); this.parentNode = null; }
  append(...nodes) {
    for (const n of nodes) { const node = n instanceof Node ? n : new Text(String(n)); node.remove(); node.parentNode = this; this.childNodes.push(node); }
  }
  replaceChildren(...nodes) { for (const c of [...this.childNodes]) c.remove(); this.scrollTop = 0; this.append(...nodes); }      // Chrome scrolls back to the top
  get textContent() { return this.childNodes.map(c => c.textContent).join(''); }
  set textContent(text) { this.replaceChildren(...(text === '' ? [] : [String(text)])); }
}
class Text extends Node {
  constructor(text) { super(); this.text = text; }
  get textContent() { return this.text; }
}
class Element extends Node {
  constructor(tag) {
    super();
    Object.assign(this, { tag, attrs: {}, listeners: {}, style: {}, dirty: undefined, checked: false, clientWidth: 900, offsetWidth: 100 });
    const names = () => (this.attrs.class || '').split(' ').filter(Boolean);
    this.classList = { contains: n => names().includes(n), add: n => { if (!names().includes(n)) this.attrs.class = [...names(), n].join(' '); },
      remove: n => { this.attrs.class = names().filter(m => m !== n).join(' '); } };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  removeAttribute(k) { delete this.attrs[k]; }
  get children() { return this.childNodes.filter(c => c instanceof Element); }
  get all() { return this.children.flatMap(c => [c, ...c.all]); }
  get options() { return this.all.filter(e => e.tag === 'option'); }
  get selectedOptions() { return [this.options.find(o => o.value === this.dirty) || this.options[0]].filter(Boolean); }
  get value() {
    if (this.tag === 'select') return this.selectedOptions[0]?.value ?? '';
    return this.dirty ?? this.attrs.value ?? (this.tag === 'option' ? this.textContent : '');
  }
  set value(v) { this.dirty = String(v); }
  addEventListener(type, f) { (this.listeners[type] ||= []).push(f); }
  fire(type, event = {}) {                                          // the event goes up through the parents, as in a browser
    for (let e = this; e; e = e.parentNode) for (const f of e.listeners?.[type] || []) f({ target: this, preventDefault() {}, ...event });
  }
  click() {
    for (let e = this; e; e = e.parentNode) if (e.inert) return;
    if (!this.disabled) this.fire('click');
  }
  closest(tag) { for (let e = this; e; e = e.parentNode) if (e.tag === tag) return e; return null; }
  contains(node) { for (let e = node; e; e = e.parentNode) if (e === this) return true; return false; }
  querySelectorAll(what) { return this.all.filter(what.startsWith('.') ? e => e.classList.contains(what.slice(1)) : e => e.tag === what); }     // a tag or a class
  querySelector(what) { return this.querySelectorAll(what)[0] || null; }
  getBoundingClientRect() { return { left: 0, top: 0 }; }
  reportValidity() { return true; }
  scrollIntoView() { seen.scrolled += 1; }
  focus() {                                                         // not what is hidden or folded away
    for (let e = this; e; e = e.parentNode) if (e.hidden || (e.parentNode?.tag === 'details' && !e.parentNode.open && e.tag !== 'summary')) return;
    seen.focused = this;
  }
  get dataset() { return { mode: this.attrs['data-mode'] }; }
}
for (const [name, attr] of [['id', 'id'], ['className', 'class'], ['name', 'name']])
  Object.defineProperty(Element.prototype, name, { get() { return this.attrs[attr] || ''; }, set(v) { this.attrs[attr] = String(v); } });
for (const name of ['hidden', 'disabled', 'inert'])
  Object.defineProperty(Element.prototype, name, { get() { return name in this.attrs; }, set(v) { if (v) this.attrs[name] = ''; else delete this.attrs[name]; } });

const build = ([tag, attrs, children]) => {
  const e = new Element(tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v ?? '');
  e.append(...children.map(c => typeof c === 'string' ? c : build(c)));
  return e;
};

module.exports = { Node, Element, build, seen };
