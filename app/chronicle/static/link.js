// Links to notes, written as Obsidian does: [[Trail ideas]]. Typing [[ in a field offers the notes.
export const LINK = /\[\[([^\]\n]+)\]\]/g
export const linksIn = text => (text || '').match(LINK) || []
export const plain = text => text.replace(LINK, (_, x) => x.split('|').pop().split('/').pop())

export function linker(el, api, act) {
  let files = [], at = 0
  const load = async () => { if (Date.now() - at > 30000) { files = await api('notes'); at = Date.now() } return files }
  const name = path => path.replace(/\.md$/, '').split('/').pop()
  // The bare name, or the whole path when two notes share the name
  const ref = path => files.filter(f => name(f).toLowerCase() === name(path).toLowerCase()).length > 1 ? path.replace(/\.md$/, '') : name(path)

  const find = q => {
    q = q.toLowerCase()
    return files.filter(f => q.split(/\s+/).every(w => f.toLowerCase().includes(w))).sort((a, b) => name(b).toLowerCase().startsWith(q) - name(a).toLowerCase().startsWith(q)).slice(0, 7)
  }
  const known = q => files.some(f => name(f).toLowerCase() === q.toLowerCase())
  const place = path => path.split('/').slice(0, -1).join('/')
  const create = async title => { const path = await api('note_new', {path: title, text: '# ' + name(title)}); files = [...files, path]; return path }

  // The same choices for the note editor, which has its own list
  attach.options = async q => {
    await load()
    return [...find(q).map(path => ({label: name(path), where: place(path), ref: async () => ref(path)})), ...(q && !known(q) ? [{label: `New note “${q}”`, where: '', ref: async () => ref(await create(q))}] : [])]
  }
  return attach
  function attach(field) {
    const box = el('div', {className: 'pick', role: 'listbox', 'aria-label': 'Notes'})
    let options = [], on = 0
    const open = () => field.value.slice(0, field.selectionStart).match(/\[\[([^\]\n]*)$/)
    const close = () => { options = []; box.remove() }
    const take = async path => {
      const m = open()
      if (!m) return close()
      const end = field.selectionStart, rest = field.value.slice(end).replace(/^\]\]/, '')
      const head = field.value.slice(0, m.index) + `[[${ref(path)}]]` + (rest.startsWith(' ') ? '' : ' ')
      field.value = head + rest
      field.setSelectionRange(head.length, head.length)
      close()
      field.dispatchEvent(new Event('input'))
      field.focus()
    }
    const make = title => act(async () => take(await create(title)))
    const draw = () => box.replaceChildren(...options.map((o, i) => el('button', {type: 'button', role: 'option', 'aria-selected': String(i === on), onclick: o.go}, o.label, o.where && el('small', {}, ' ' + o.where))))
    async function look() {
      if (!open()) return close()
      try { await load() } catch { return close() }
      const m = open()
      if (!m || !field.isConnected) return close()
      const q = m[1].trim()
      options = find(q).map(path => ({label: name(path), where: place(path), go: () => take(path)}))
      if (q && !known(q)) options.push({label: `New note “${q}”`, go: () => make(q)})
      on = 0
      draw()
      if (!options.length) box.remove()
      else if (!box.isConnected) field.after(box)
    }
    box.addEventListener('mousedown', e => e.preventDefault()) // keep the cursor in the field
    field.addEventListener('input', look)
    field.addEventListener('blur', () => setTimeout(() => { if (document.activeElement !== field) close() }, 200))
    field.addEventListener('keydown', e => {
      if (!options.length || !box.isConnected) return
      const step = {ArrowDown: 1, ArrowUp: -1}[e.key]
      if (step) { on = (on + step + options.length) % options.length; draw() }
      else if (e.key === 'Enter' || e.key === 'Tab') options[on].go()
      else if (e.key === 'Escape') close()
      else return
      e.preventDefault(); e.stopImmediatePropagation()
    }, true)
    // A button that starts a link, for those who don't know about [[
    return el('button', {type: 'button', className: 'linkit', title: 'Link a note', onmousedown: e => e.preventDefault(), onclick: () => {
      field.focus()
      if (!open()) field.setRangeText('[[', field.selectionStart, field.selectionEnd, 'end')
      field.dispatchEvent(new Event('input'))
    }}, 'Link a note')
  }
}
