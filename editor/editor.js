// Type in the formatted note while the Markdown underneath stays exactly as written: the marks (##, **, [](...))
// are only hidden, never rewritten. They show while the cursor is on them.
import {EditorState, StateField, Prec, Transaction} from '@codemirror/state'
import {EditorView, ViewPlugin, Decoration, WidgetType, keymap, placeholder} from '@codemirror/view'
import {defaultKeymap, history, historyKeymap, indentMore, indentLess} from '@codemirror/commands'
import {syntaxTree, ensureSyntaxTree, indentUnit} from '@codemirror/language'
import {markdown, markdownLanguage, insertNewlineContinueMarkup} from '@codemirror/lang-markdown'
import {autocompletion, startCompletion} from '@codemirror/autocomplete'

const make = (tag, className, text) => Object.assign(document.createElement(tag), {className, textContent: text ?? ''})
const WIKI = /\[\[([^\]\n]+)\]\]/g
const wikiName = x => x.split('|').pop().split('/').pop()
const MARKUP = /^(\s*)(?:(?:[-*+]|\d+[.)]) (?:\[[ xX]\] )?|#{1,6} |> ?)/

class Bullet extends WidgetType {
  eq() { return true }
  toDOM() { return make('span', 'md-bullet', '•') }
}
class Rule extends WidgetType {
  eq() { return true }
  toDOM() { return make('span', 'md-rule') }
}
class Box extends WidgetType {
  constructor(on, label) { super(); this.on = on; this.label = label }
  eq(o) { return o.on === this.on && o.label === this.label }
  toDOM(view) {
    const b = make('button', 'md-box')
    b.type = 'button'; b.tabIndex = -1
    b.setAttribute('role', 'checkbox'); b.setAttribute('aria-checked', String(this.on)); b.setAttribute('aria-label', this.label)
    b.onmousedown = e => e.preventDefault()
    b.onclick = () => {
      const line = view.state.doc.lineAt(view.posAtDOM(b)), at = line.text.search(/\[[ xX]\]/)
      if (at >= 0) view.dispatch({changes: {from: line.from + at + 1, to: line.from + at + 2, insert: this.on ? ' ' : 'x'}})
    }
    return b
  }
  ignoreEvent() { return true }
}

// A few words with links, bold and code in them, for the cells of a table
function inline(text) {
  const out = document.createDocumentFragment(), find = /\[\[([^\]]+)\]\]|\[([^\]]+)\]\((https?:[^)\s]+)\)|(https?:\/\/[^\s)|]+)|\*\*(.+?)\*\*|`([^`]+)`/g
  let at = 0
  for (const m of text.matchAll(find)) {
    out.append(text.slice(at, m.index))
    const link = m[1] || m[3] || m[4]
    const el = make(link ? 'a' : m[5] ? 'strong' : 'code', link ? 'md-link' : '', m[1] ? wikiName(m[1]) : m[2] || m[4] || m[5] || m[6])
    if (m[1]) el.dataset.note = m[1]; else if (link) el.dataset.url = link
    if (m[5]) el.replaceChildren(inline(m[5]))
    out.append(el)
    at = m.index + m[0].length
  }
  out.append(text.slice(at))
  return out
}
class Table extends WidgetType {
  constructor(text) { super(); this.text = text }
  eq(o) { return o.text === this.text }
  toDOM(view) {
    const wrap = make('div', 'md-table'), table = wrap.appendChild(document.createElement('table'))
    const cells = row => row.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map(x => x.trim().replace(/\\\|/g, '|'))
    this.text.split('\n').forEach((row, i) => {
      if (i === 1 || !row.trim()) return
      const tr = table.appendChild(document.createElement('tr'))
      for (const c of cells(row)) tr.appendChild(document.createElement(i ? 'td' : 'th')).append(inline(c))
    })
    wrap.onmousedown = e => {
      if (e.target.closest('.md-link')) return
      e.preventDefault()
      const row = [...table.rows].indexOf(e.target.closest('tr')), doc = view.state.doc, line = doc.lineAt(view.posAtDOM(wrap)).number + (row > 0 ? row + 1 : 0)
      view.dispatch({selection: {anchor: doc.line(Math.min(line, doc.lines)).to}})
      view.focus()
    }
    return wrap
  }
  ignoreEvent() { return true }
}

const touches = (state, from, to) => state.selection.ranges.some(r => r.from <= to && r.to >= from)
const hide = Decoration.replace({}), bullet = Decoration.replace({widget: new Bullet()}), rule = Decoration.replace({widget: new Rule()})

function paint(view) {
  const {state} = view, {doc} = state, out = [], solid = []
  const on = (from, to) => view.hasFocus && touches(state, from, to)
  const add = (deco, from, to) => { if (to > from) out.push(deco.range(from, to)) }
  const mark = (cls, from, to, attributes) => add(Decoration.mark({class: cls, attributes}), from, to)
  const lines = (cls, from, to) => { for (let l = doc.lineAt(from); ; l = doc.line(l.number + 1)) { out.push(Decoration.line({class: cls}).range(l.from)); if (l.to >= to || l.number === doc.lines) break } }
  const swap = (deco, from, to) => { if (to > from) { out.push(deco.range(from, to)); solid.push(deco.range(from, to)) } }
  for (const {from, to} of view.visibleRanges) {
    syntaxTree(state).iterate({from, to, enter: n => {
      const name = n.name, line = doc.lineAt(n.from), kids = () => { const a = []; for (let c = n.node.firstChild; c; c = c.nextSibling) a.push(c); return a }
      if (/^ATXHeading/.test(name)) {
        lines('md-h md-h' + name.at(-1), n.from, n.from)
        const m = line.text.slice(n.from - line.from).match(/^#+[ \t]+/)
        if (m && n.from + m[0].length <= line.to) swap(hide, n.from, n.from + m[0].length)
      } else if (name === 'StrongEmphasis' || name === 'Emphasis' || name === 'Strikethrough' || name === 'InlineCode') {
        const marks = kids().filter(c => /Mark$/.test(c.name))
        mark({StrongEmphasis: 'md-b', Emphasis: 'md-i', Strikethrough: 'md-s', InlineCode: 'md-code'}[name], n.from, n.to)
        if (!on(n.from, n.to)) marks.forEach(c => add(hide, c.from, c.to))
      } else if (name === 'Link') {
        const url = n.node.getChild('URL'), marks = n.node.getChildren('LinkMark')
        if (!url || marks.length < 2) return
        const open = on(n.from, n.to)
        mark('md-link', n.from + 1, marks[1].from, open ? {} : {'data-url': doc.sliceString(url.from, url.to)})
        if (!open) { add(hide, n.from, n.from + 1); add(hide, marks[1].from, n.to) }
        return false
      } else if (name === 'URL') {
        const url = doc.sliceString(n.from, n.to)
        if (/^https?:/.test(url)) mark('md-link', n.from, n.to, on(n.from, n.to) ? {} : {'data-url': url})
      } else if (name === 'ListMark') {
        const m = line.text.slice(n.from - line.from).match(/^([-*+]|\d+[.)])[ \t]+(\[[ xX]\])[ \t]/)
        let deep = -1
        for (let p = n.node.parent; p; p = p.parent) if (p.name === 'ListItem') deep++
        lines('md-li md-d' + Math.min(deep, 3), n.from, n.from)
        if (/^[ \t]+$/.test(doc.sliceString(line.from, n.from))) swap(hide, line.from, n.from) // the indent is drawn by the style
        if (m) {
          const done = m[2] !== '[ ]', label = line.text.slice(n.from - line.from + m[0].length).trim()
          swap(Decoration.replace({widget: new Box(done, label)}), n.from, n.from + m[0].length)
          if (done) mark('md-done', n.from + m[0].length, line.to)
        } else if (n.to - n.from === 1 && /[ \t]/.test(doc.sliceString(n.to, n.to + 1))) swap(bullet, n.from, n.to)
      } else if (name === 'HorizontalRule') {
        if (!on(line.from, line.to)) add(rule, n.from, n.to)
      } else if (name === 'Blockquote') lines('md-quote', n.from, n.to)
      else if (name === 'QuoteMark') { if (!on(line.from, line.to)) add(hide, n.from, n.to) }
      else if (name === 'FencedCode' || name === 'Table') lines('md-mono', n.from, n.to)
    }})
    const text = doc.sliceString(from, to)
    for (const m of text.matchAll(WIKI)) {
      const a = from + m.index, b = a + m[0].length
      if (on(a, b)) { mark('md-link', a, b); continue }
      const shown = b - 2 - wikiName(m[1]).length
      add(hide, a, shown); add(hide, b - 2, b)
      mark('md-link', shown, b - 2, {'data-note': m[1]})
    }
  }
  return {all: Decoration.set(out, true), solid: Decoration.set(solid, true)}
}
const formatted = ViewPlugin.fromClass(class {
  constructor(view) { Object.assign(this, paint(view)) }
  update(u) { if (u.docChanged || u.viewportChanged || u.selectionSet || u.focusChanged || syntaxTree(u.startState) !== syntaxTree(u.state)) Object.assign(this, paint(u.view)) }
}, {decorations: v => v.all, provide: p => EditorView.atomicRanges.of(view => view.plugin(p)?.solid || Decoration.none)})

function drawTables(state) {
  const out = []
  ;(ensureSyntaxTree(state, state.doc.length, 200) || syntaxTree(state)).iterate({enter: n => {
    if (n.name !== 'Table') return
    const from = state.doc.lineAt(n.from).from, to = state.doc.lineAt(n.to).to
    if (!touches(state, from, to)) out.push(Decoration.replace({widget: new Table(state.doc.sliceString(from, to)), block: true}).range(from, to))
    return false
  }})
  return Decoration.set(out)
}
const tables = StateField.define({
  create: drawTables,
  update: (old, tr) => tr.docChanged || tr.selection || syntaxTree(tr.startState) !== syntaxTree(tr.state) ? drawTables(tr.state) : old,
  provide: f => EditorView.decorations.from(f),
})

// --- commands ---
// Backspace right behind a bullet, box or heading takes that away, or moves a nested item out one level
function unmark(view) {
  const {state} = view, r = state.selection.main, line = state.doc.lineAt(r.head)
  const m = r.empty && line.text.slice(0, r.head - line.from).match(MARKUP)
  if (!m || line.from + m[0].length !== r.head) return false
  if (m[1]) return indentLess(view)
  view.dispatch({changes: {from: line.from, to: r.head}, userEvent: 'delete'})
  return true
}
const inList = f => view => /^\s*([-*+]|\d+[.)]) /.test(view.state.doc.lineAt(view.state.selection.main.head).text) && f(view)
const wrap = sign => view => {
  const {state} = view, r = state.selection.main, n = sign.length
  const word = r.empty ? state.wordAt(r.head) || r : r, {from, to} = word
  // Typed some bold words and pressed the key again: go on in plain text
  if (r.empty && r.head === to && from !== to && state.sliceDoc(to, to + n) === sign) { view.dispatch({selection: {anchor: to + n}}); view.focus(); return true }
  const has = state.sliceDoc(from - n, from) === sign && state.sliceDoc(to, to + n) === sign
  view.dispatch(has ? {changes: [{from: from - n, to: from}, {from: to, to: to + n}]}
    : {changes: [{from, insert: sign}, {from: to, insert: sign}], selection: r.empty && from !== to ? {anchor: r.head + n} : {anchor: from + n, head: to + n}})
  view.focus()
  return true
}
// Make the chosen lines a heading, a list or boxes; again to go back
const prefix = (sign, same) => view => {
  const {state} = view, r = state.selection.main, rows = []
  for (let n = state.doc.lineAt(r.from).number; n <= state.doc.lineAt(r.to).number; n++) rows.push(state.doc.line(n))
  const full = rows.length > 1 ? rows.filter(l => l.text.trim()) : rows, all = full.every(l => same.test(l.text))
  const changes = state.changes(full.map(l => { const m = l.text.match(MARKUP), space = l.text.match(/^\s*/)[0].length; return {from: l.from + space, to: l.from + (m ? m[0].length : space), insert: all ? '' : sign} }))
  view.dispatch({changes, selection: {anchor: changes.mapPos(r.anchor, 1), head: changes.mapPos(r.head, 1)}})
  view.focus()
  return true
}

export function createEditor({parent, text, nonce, label, onChange, onBlur, openNote, noteOptions}) {
  const complete = async c => {
    const m = c.matchBefore(/\[\[[^\]\n]*/)
    if (!m) return null
    const options = await noteOptions(m.text.slice(2).trim())
    return {from: m.from, filter: false, options: options.map(o => ({label: o.label, detail: o.where, apply: async (view, _, from, to) => {
      const link = `[[${await o.ref()}]]`, end = view.state.sliceDoc(to, to + 2) === ']]' ? to + 2 : to
      view.dispatch({changes: {from, to: end, insert: link}, selection: {anchor: from + link.length}})
    }}))}
  }
  const links = {
    mousedown: e => { if (e.target.closest?.('[data-url],[data-note]') && !e.shiftKey) { e.preventDefault(); return true } },
    click: e => {
      const a = e.target.closest?.('[data-url],[data-note]')
      if (!a) return false
      e.preventDefault()
      if (a.dataset.note) openNote(a.dataset.note.split(/[|#]/)[0]); else if (/^https?:/.test(a.dataset.url)) window.open(a.dataset.url, '_blank', 'noopener')
      return true
    },
  }
  const view = new EditorView({parent, state: EditorState.create({doc: text, extensions: [
    EditorView.cspNonce.of(nonce), history(), EditorView.lineWrapping, indentUnit.of('\t'), EditorState.tabSize.of(4), placeholder('Write something…'),
    markdown({base: markdownLanguage, addKeymap: false}), formatted, tables,
    autocompletion({override: [complete], icons: false}),
    Prec.high(keymap.of([{key: 'Enter', run: insertNewlineContinueMarkup}, {key: 'Backspace', run: unmark}, {key: 'Tab', run: inList(indentMore)}, {key: 'Shift-Tab', run: inList(indentLess)},
      {key: 'Mod-b', run: wrap('**')}, {key: 'Mod-i', run: wrap('*')}])),
    keymap.of([...defaultKeymap, ...historyKeymap]),
    EditorView.contentAttributes.of({'aria-label': label, spellcheck: 'true', autocorrect: 'on', autocapitalize: 'sentences'}),
    EditorView.updateListener.of(u => { if (u.docChanged && !u.transactions.some(t => t.annotation(Transaction.remote))) onChange() }),
    EditorView.domEventHandlers({...links, blur: () => { onBlur() }}),
  ]})})
  return {
    text: () => view.state.doc.toString(),
    focusEnd: () => { view.dispatch({selection: {anchor: view.state.doc.length}}); view.focus() },
    destroy: () => view.destroy(),
    // Put in a newer text by changing only what differs, so that the cursor stays where it is
    set(next) {
      next = next.replace(/\r\n?/g, '\n')
      const now = view.state.doc.toString()
      let a = 0, b = 0
      while (a < now.length && now[a] === next[a]) a++
      while (b < Math.min(now.length, next.length) - a && now.at(-1 - b) === next.at(-1 - b)) b++
      view.dispatch({changes: {from: a, to: now.length - b, insert: next.slice(a, next.length - b)}, annotations: [Transaction.remote.of(true), Transaction.addToHistory.of(false)]})
    },
    tools: {
      bold: () => wrap('**')(view), italic: () => wrap('*')(view), heading: () => prefix('## ', /^\s*#{1,6} /)(view),
      list: () => prefix('- ', /^\s*[-*+] (?!\[[ xX]\] )/)(view), box: () => prefix('- [ ] ', /^\s*[-*+] \[[ xX]\] /)(view),
      link: () => { const p = view.state.selection.main; view.dispatch({changes: {from: p.from, to: p.to, insert: '[['}, selection: {anchor: p.from + 2}}); view.focus(); startCompletion(view) },
    },
  }
}
