import {planScreen, rich, move, hasDrafts} from './plan.js'
import {addDays} from './quick.js'
import {linker, linksIn, plain} from './link.js'
const $ = id => document.getElementById(id)
let state, today, current = {tab: 'plan'}, turn = 0

// Build elements from data; text is always set as text, never as HTML
function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag)
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v)
    else if (k in e && k !== 'list') e[k] = v
    else e.setAttribute(k, v === true ? '' : v)
  }
  e.append(...kids.flat(2).filter(x => x != null && x !== false))
  return e
}

async function api(action, body = {}) {
  let r
  try {
    r = await fetch('/api/' + action, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Chronicle': '1'}, body: JSON.stringify(body)})
  } catch { throw new Error("Can't reach the server. Check your connection.") }
  if (r.status === 401) { location.href = '/login'; throw new Error('Signing in') }
  const data = await r.json().catch(() => ({error: 'Something went wrong on the server.'}))
  if (!r.ok) throw new Error(data.error)
  return data
}

let timer
function toast(text, undo) {
  $('toast').replaceChildren(el('span', {}, text), undo ? el('button', {onclick: () => act(async () => { toast(await api('undo')); await show() })}, 'Undo') : '')
  $('toast').hidden = false
  clearTimeout(timer)
  timer = setTimeout(() => $('toast').hidden = true, undo ? 8000 : 4000)
}
async function act(work) { try { await work() } catch (e) { toast(e.message) } }

const attach = linker(el, api, act)

// Line icons, drawn here so that no picture has to load
const ICONS = {
  plan: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  week: '<rect x="3.5" y="5" width="17" height="15.5" rx="3"/><path d="M3.5 10h17M8 3v4M16 3v4"/>', notes: '<path d="M14 3.5H7.5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2V8zM14 3.5V8h4.5M9 12.5h6M9 16h4"/>',
  find: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>', view: '<path d="M4 6h16l-6.2 7.2V19l-3.6-2v-3.8z"/>', plus: '<path d="M12 5v14M5 12h14"/>',
  list: '<path d="M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01"/>', box: '<rect x="4" y="4" width="16" height="16" rx="4"/><path d="m8.5 12.2 2.4 2.4 4.6-5"/>', link: '<path d="M10 14a4 4 0 0 0 5.7 0l3.1-3.1a4 4 0 0 0-5.7-5.7L12 6.3M14 10a4 4 0 0 0-5.7 0l-3.1 3.1a4 4 0 0 0 5.7 5.7L12 17.7"/>',
}
function icon(name) {
  const e = el('span', {className: 'icon', 'aria-hidden': 'true'})
  e.innerHTML = `<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICONS[name]}</svg>`
  return e
}
// Ask for one line of text; null if the person backs out
const ask = (label, button, placeholder = '') => new Promise(done => {
  let answer = null
  const input = el('input', {required: true, placeholder, enterkeyhint: 'done'})
  $('edit').replaceChildren(el('form', {onsubmit: e => { e.preventDefault(); answer = input.value.trim() || null; $('edit').close() }}, el('label', {}, label, input),
    el('div', {className: 'ends'}, el('button', {type: 'button', onclick: () => $('edit').close()}, 'Cancel'), el('button', {className: 'primary'}, button))))
  $('edit').addEventListener('close', () => done(answer), {once: true})
  $('edit').showModal()
  input.focus()
})

// --- rows ---
const time = iso => new Date(iso).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit', timeZone: state.timezone})

function taskRow(t, onDay) {
  const tick = el('button', {className: 'tick', role: 'checkbox', 'aria-checked': String(t.done), 'aria-label': 'Done: ' + t.title, onclick: () => act(async () => {
    tick.disabled = true
    try { await api('task_done', {id: t.id, done: !t.done}) } finally { tick.disabled = false }
    toast(t.done ? 'Opened again' : 'Done', true)
    await show()
  })})
  const facts = [t.list !== state.default_list && t.list, t.repeats && 'Repeats', t.priority !== 'none' && t.priority + ' priority'].filter(Boolean).join(' · ')
  const text = [...linksIn(t.title), t.notes].filter(Boolean).join('\n')
  const sub = (text || facts) && [text && el('div', {}, rich(el, go, text)), facts]
  return el('div', {className: 'row' + (t.done ? ' done' : '')}, tick, el('button', {className: 'open', onclick: () => edit(t)}, plain(t.title)),
    el('span', {className: 'when'}, onDay ? (t.timed ? time(t.due) : '') : t.due_label), sub && el('div', {className: 'sub'}, sub))
}
const eventRow = (e, onDay) => el('div', {className: 'row'}, el('span', {className: 'bar'}), e.editable ? el('button', {className: 'open', onclick: () => editEvent(e)}, plain(e.title)) : e.link ? el('a', {className: 'open', href: e.link, target: '_blank', rel: 'noopener'}, e.title) : el('span', {}, e.title),
  el('span', {className: 'when'}, !onDay ? e.when : e.timed && e.start.slice(0, 10) === onDay ? [time(e.start), e.end > e.start && el('span', {className: 'until'}, ' – ' + time(e.end))] : 'All day'), e.location && el('div', {className: 'sub'}, e.location), linksIn(e.title + ' ' + e.notes).length > 0 && el('div', {className: 'sub'}, rich(el, go, linksIn(e.title + ' ' + e.notes).join('  '))))
const noteRow = (n, name) => el('button', {className: 'file', onclick: () => go({tab: 'notes', path: n.path})}, typeof name === 'string' ? name : n.path.replace(/\.md$/, ''), n.lines?.length ? el('div', {className: 'quiet'}, n.lines[0]) : '')

// --- edit a reminder ---
function edit(t) {
  const [day, clock] = t.due ? [t.due.slice(0, 10), t.timed ? t.due.slice(11, 16) : ''] : ['', '']
  const f = {
    title: el('input', {value: t.title, required: true}), day: el('input', {type: 'date', value: day, disabled: t.repeats}), clock: el('input', {type: 'time', value: clock, disabled: t.repeats}),
    list: el('select', {}, state.lists.map(x => el('option', {selected: x === t.list}, x))),
    priority: el('select', {}, ['none', 'low', 'medium', 'high'].map(x => el('option', {value: x, selected: x === t.priority}, x[0].toUpperCase() + x.slice(1)))), notes: el('textarea', {rows: 4, value: t.notes}),
  }
  const save = async e => {
    e.preventDefault()
    await act(async () => {
      const change = {id: t.id}
      if (f.title.value !== t.title) change.title = f.title.value
      if (f.notes.value !== t.notes) change.notes = f.notes.value
      if (f.list.value !== t.list) change.list = f.list.value
      if (f.priority.value !== t.priority) change.priority = f.priority.value
      if (f.day.value !== day || f.clock.value !== clock) change.due = dueOf(f.day.value, f.clock.value)
      $('edit').close()
      if (Object.keys(change).length === 1) return
      await api('task_update', change)
      toast('Saved', true)
      await show()
    })
  }
  $('edit').replaceChildren(el('form', {onsubmit: save}, el('label', {}, 'Title', f.title),
    el('div', {className: 'pair'}, el('label', {}, 'Date', f.day), el('label', {}, 'Time', f.clock)),
    el('div', {className: 'pair'}, el('label', {}, 'List', f.list), el('label', {}, 'Priority', f.priority)),
    el('label', {}, 'Notes', f.notes), attach(f.notes), t.repeats && el('p', {className: 'quiet'}, 'This repeats. Change its date or tick it off in Apple Reminders.'),
    el('div', {className: 'ends'}, el('button', {type: 'button', className: 'danger', onclick: () => act(async () => { $('edit').close(); await api('task_delete', {id: t.id}); toast('Deleted', true); await show() })}, 'Delete'),
      el('button', {type: 'button', onclick: () => $('edit').close()}, 'Cancel'), el('button', {className: 'primary'}, 'Save'))))
  openEdit(f.title, moves(t))
}
const mouse = matchMedia('(hover: hover)'), roomy = matchMedia('(min-width: 1000px)')
function openEdit(title, extra) {
  if (extra) title.closest('label').after(extra)
  $('edit').showModal()
  if (mouse.matches) title.select() // on a phone this would bring up the keyboard
  else document.activeElement?.blur()
}
// Quick ways to move something, also for a phone, where nothing can be dragged
function moves(item) {
  const now = (item.start || item.due || '').slice(0, 10)
  const chip = (label, day) => el('button', {type: 'button', className: 'tag', disabled: day === now, 'aria-pressed': String(day === now), onclick: () => act(async () => { $('edit').close(); await move(api, item, day); toast('Moved', true); await show() })}, label)
  const name = n => new Date(addDays(today, n) + 'T12:00Z').toLocaleDateString('en-US', {weekday: 'short', timeZone: 'UTC'})
  const step = (label, by) => current.tab === 'plan' && plan.canNudge(item) && el('button', {type: 'button', className: 'tag', onclick: () => plan.nudge(item, by)}, label)
  return el('div', {className: 'bits', role: 'group', 'aria-label': 'Move to'}, step('↑ Up', -1), step('↓ Down', 1), !item.repeats && [chip('Today', today), chip('Tomorrow', addDays(today, 1)), [2, 3, 4, 5, 6].map(n => chip(name(n), addDays(today, n))),
    now && chip('+1 week', addDays(now, 7)), !item.start && chip('Someday', '')])
}
// --- edit an event, or make one ---
function editEvent(e) {
  const isNew = !e.id, times = isNew ? !!e.clock : e.timed
  const [day, clock, lastDay, endClock] = isNew ? [e.day || today, e.clock || '', '', ''] : [e.start.slice(0, 10), times ? e.start.slice(11, 16) : '', e.end.slice(0, 10), times ? e.end.slice(11, 16) : '']
  const f = {
    title: el('input', {value: e.title, required: true}), day: el('input', {type: 'date', value: day, required: true}), clock: el('input', {type: 'time', value: clock}),
    lastDay: el('input', {type: 'date', value: lastDay}), endClock: el('input', {type: 'time', value: endClock}),
    location: el('input', {value: e.location || ''}), notes: el('textarea', {rows: 3, value: e.notes || ''}),
    calendar: el('select', {}, state.event_calendars.map(x => el('option', {}, x))),
  }
  const save = ev => {
    ev.preventDefault()
    act(async () => {
      if (f.endClock.value && !f.clock.value) throw new Error('Give a start time too, or clear both for a whole day.')
      const start = dueOf(f.day.value, f.clock.value)
      const end = f.clock.value ? (f.endClock.value ? dueOf(f.lastDay.value || f.day.value, f.endClock.value) : null) : f.lastDay.value || null
      const change = isNew ? {title: f.title.value, start, end, calendar: f.calendar.value, location: f.location.value, notes: f.notes.value} : {id: e.id}
      if (!isNew) {
        for (const k of ['title', 'location', 'notes']) if (f[k].value !== e[k]) change[k] = f[k].value
        const endMoved = f.lastDay.value !== lastDay || f.endClock.value !== endClock || !f.clock.value !== !clock
        if (f.day.value !== day || f.clock.value !== clock || endMoved) { change.start = start; if (endMoved && end) change.end = end }
      }
      if (isNew || Object.keys(change).length > 1) { await api(isNew ? 'event_add' : 'event_update', change); toast(isNew ? 'Added' : 'Saved', true) }
      $('edit').close()
      if (isNew) $('add-title').value = $('add-day').value = $('add-time').value = ''
      await show()
    })
  }
  $('edit').replaceChildren(el('form', {onsubmit: save}, el('label', {}, 'Event', f.title),
    el('div', {className: 'pair'}, el('label', {}, 'Starts', f.day), el('label', {}, 'Time (optional)', f.clock)),
    el('div', {className: 'pair'}, el('label', {}, 'Ends', f.lastDay), el('label', {}, 'Time', f.endClock)),
    el('label', {}, 'Place', f.location), isNew ? el('label', {}, 'Calendar', f.calendar) : el('p', {className: 'quiet'}, e.calendar + (e.repeats ? ' · Repeats. Only this one changes.' : '')),
    el('label', {}, 'Notes', f.notes), attach(f.notes),
    el('div', {className: 'ends'}, !isNew && el('button', {type: 'button', className: 'danger', onclick: () => act(async () => { await api('event_delete', {id: e.id}); $('edit').close(); toast('Deleted', true); await show() })}, 'Delete'),
      el('button', {type: 'button', onclick: () => $('edit').close()}, 'Cancel'), el('button', {className: 'primary'}, 'Save'))))
  openEdit(f.title, !isNew && moves(e))
}
const dueOf = (day, clock) => day ? day + (clock ? 'T' + clock : '') : clock ? today + 'T' + clock : ''

// --- views ---
const section = (title, rows, cls = '') => rows.length ? [el('h2', {className: cls}, title), ...rows] : []
const unread = r => { $('notice').textContent = r.unreadable_calendars?.length ? "Couldn't read these calendars: " + r.unreadable_calendars.join(', ')
  : !state.calendars.length ? 'No calendar is connected yet, so events are missing. The README says how to connect one.' : '' }

const plan = planScreen({el, api, act, toast, go, show, getState: () => state, taskRow, eventRow, attach})
let typing
const screens = {
  async plan() { const parts = await plan.screen(); today = state.today; unread(plan.unread()); return parts },
  async find() {
    const q = current.q ??= {text: '', tags: [], lists: [], when: 'any', show: ['tasks', 'events', 'notes']}
    const empty = !q.text && !q.tags.length
    const r = await api('find', {...q, include_done: !!current.done})
    unread(r)
    const input = el('input', {type: 'search', value: q.text, placeholder: 'Search everything', enterkeyhint: 'search', 'aria-label': 'Search everything', 'data-key': 'search', oninput: () => { q.text = input.value; clearTimeout(typing); typing = setTimeout(() => act(show), 250) }})
    const tags = [...new Set([...q.tags, ...[...r.tasks, ...r.events, ...r.notes].flatMap(x => x.tags)])].slice(0, 30)
    const chip = (text, on, change) => el('button', {className: 'tag', 'aria-pressed': String(on), onclick: () => { change(); act(show) }}, text)
    const flip = (arr, x) => arr.includes(x) ? arr.splice(arr.indexOf(x), 1) : arr.push(x)
    return [el('h1', {}, 'Search'), state.views.length > 0 && el('div', {className: 'bits slide only-phone', role: 'group', 'aria-label': 'Saved views'}, state.views.map(v => el('button', {className: 'tag', onclick: () => go({tab: 'view', name: v.name})}, icon('view'), v.name))),
      el('div', {className: 'bits search'}, input, chip('Show done', !!current.done, () => current.done = !current.done)),
      el('div', {className: 'bits slide'}, state.lists.length > 1 && state.lists.map(x => chip(x, q.lists.includes(x), () => flip(q.lists, x))), tags.map(x => chip('#' + x, q.tags.includes(x), () => flip(q.tags, x)))),
      (!empty || q.lists.length > 0) && el('button', {onclick: () => act(async () => {
        const name = await ask('Name this view', 'Save view'); if (!name) return
        await api('view_save', {...q, name}); await refresh(); go({tab: 'view', name})
      })}, 'Save as a view'), results(r)]
  },
  async view() {
    const r = await api('view', {name: current.name}); unread(r)
    return [el('button', {className: 'back only-phone', onclick: () => go({tab: 'find'})}, '‹ Search'), el('h1', {}, r.view.name), results(r), el('p', {}, el('button', {className: 'quiet', onclick: () => act(async () => {
      if (!confirm(`Remove the view "${r.view.name}"? Its items stay.`)) return
      await api('view_remove', {name: r.view.name}); await refresh(); go({tab: 'plan'})
    })}, 'Remove this view'))]
  },
  async notes() {
    const mine = turn
    if (!roomy.matches) return current.path ? await note(await api('note', {path: current.path}), mine) : noteList(await api('notes'))
    const [files, n] = await Promise.all([api('notes'), current.path && api('note', {path: current.path})])
    return [el('div', {className: 'split'}, el('aside', {'data-scroll': 'notes'}, noteList(files, n?.path)),
      el('section', {}, n ? await note(n, mine) : el('p', {className: 'quiet empty'}, 'Pick a note to open it here.')))]
  },
}
let nameFilter = ''
function noteList(files, open) {
  const list = el('div'), filter = el('input', {type: 'search', value: nameFilter, placeholder: 'Filter by name', 'aria-label': 'Filter by name', 'data-key': 'note-filter', oninput: () => { nameFilter = filter.value; draw() }})
  const draw = () => {
    const folders = new Map([['', []]]) // loose notes first, then one group for each folder
    for (const path of files.filter(f => f.toLowerCase().includes(nameFilter.toLowerCase()))) {
      const at = path.lastIndexOf('/'), folder = path.slice(0, Math.max(at, 0)), row = noteRow({path}, path.slice(at + 1).replace(/\.md$/, ''))
      if (path === open) row.setAttribute('aria-current', 'page')
      folders.set(folder, [...folders.get(folder) || [], row])
    }
    const groups = [...folders].filter(([, rows]) => rows.length)
    list.replaceChildren(...groups.length ? groups.flatMap(([folder, rows]) => [folder && el('h2', {}, folder), el('div', {className: 'files'}, rows)]).filter(Boolean) : [el('p', {className: 'quiet'}, 'No note has that name')])
  }
  draw()
  return [el('header', {className: 'top'}, el('h1', {}, 'Notes'), el('button', {onclick: () => act(async () => {
    const path = await ask('Name, with a folder if you like', 'Create note', 'travel/Tokyo'); if (path) go({tab: 'notes', path: await api('note_new', {path, text: '# ' + path.split('/').pop()}), editing: true})
  })}, 'New note')), el('div', {className: 'bits search'}, filter), list]
}
const results = r => {
  const out = [section('Reminders', r.tasks.map(t => taskRow(t))), section('Events', r.events.map(e => eventRow(e))), section('Notes', r.notes.map(noteRow))].flat()
  return out.length ? out : el('p', {className: 'quiet'}, 'Nothing matches')
}

// --- a note: click it and type. It saves by itself ---
let writing = null // the open note: {dirty(), save(), refresh()}
async function note(n, mine) {
  const page = document.querySelector('meta[name=chronicle]').dataset
  const {createEditor} = await import('./editor.js?v=' + page.editor)
  if (mine !== turn) return [] // already somewhere else
  let saved, timer, going = null
  const status = el('span', {className: 'quiet', role: 'status'}), box = el('div', {className: 'note'})
  const editor = createEditor({parent: box, text: n.text, nonce: page.nonce, label: 'Note text', noteOptions: attach.options, openNote: path => go({tab: 'notes', path}),
    onChange: () => { status.textContent = '…'; clearTimeout(timer); timer = setTimeout(() => act(save), 2500) }, onBlur: () => act(save)})
  saved = editor.text() // not n.text: the editor has its own line ends
  const dirty = () => editor.text() !== saved
  const take = r => { n.version = r.version; editor.set(r.text); saved = editor.text() }
  async function save() {
    clearTimeout(timer)
    if (going) { await going.catch(() => {}); return save() }
    if (!dirty()) return
    const sent = editor.text()
    status.textContent = 'Saving…'
    try {
      going = api('note_save', {path: n.path, text: sent, version: n.version})
      const r = await going
      if (r.text === sent || r.text === sent + '\n') { n.version = r.version; saved = sent }
      else if (editor.text() === sent) take(r) // someone else changed it too: show the merged text. If you typed on meanwhile, the next save merges again
      if (r.both) toast('This was also changed somewhere else, in the same place. Both versions are here.')
      status.textContent = dirty() ? '…' : 'Saved'
      if (dirty()) timer = setTimeout(() => act(save), 1500)
    } catch (e) { status.textContent = 'Not saved'; throw e } finally { going = null }
  }
  // Back on this page: show what changed elsewhere, such as by an assistant
  async function refresh() {
    if (dirty()) return save()
    const r = await api('note', {path: n.path})
    if (!dirty() && r.version !== n.version) take(r)
  }
  writing = {dirty, save, refresh, focus: editor.focusEnd, destroy: () => { clearTimeout(timer); editor.destroy() }}
  if (current.editing) { current.editing = false; requestAnimationFrame(editor.focusEnd) }
  const tool = (what, face, name, cls = '') => el('button', {type: 'button', className: cls, title: name, 'aria-label': name, onmousedown: e => e.preventDefault(), onclick: () => editor.tools[what]()}, face)
  const pin = el('button', {className: 'tag pin', title: 'Keep this note beside the plan', onclick: () => act(async () => { state.pinned = await api('note_pin', {path: n.path, on: !state.pinned.includes(n.path)}); pinned() })})
  const pinned = () => { const on = state.pinned.includes(n.path); pin.textContent = on ? 'Pinned' : 'Pin'; pin.setAttribute('aria-pressed', on) }
  pinned()
  const tools = el('div', {className: 'tools', role: 'toolbar', 'aria-label': 'Format'}, tool('bold', 'B', 'Bold', 'b'), tool('italic', 'I', 'Italic', 'i'), tool('heading', 'H', 'Heading', 'b'), tool('list', icon('list'), 'List'), tool('box', icon('box'), 'Checkbox'), tool('link', icon('link'), 'Link a note'))
  if (roomy.matches) tools.append(status, pin)
  return [!roomy.matches && el('header', {className: 'top note-head'}, el('button', {className: 'back', onclick: () => go({tab: 'notes'})}, '‹ All notes'), status, pin), tools,
    !/^\s*# /.test(n.text) && el('h1', {}, n.path.split('/').pop().replace(/\.md$/, '')), box]
}
// Save what is still being written before leaving it. False: stay
async function leave() {
  if (writing?.dirty()) try { await writing.save() } catch (e) { if (!confirm(`${e.message}\nLeave without saving?`)) return false }
  writing?.destroy()
  writing = null
  return true
}

// --- moving around ---
function tabs() {
  const all = [['Plan', {tab: 'plan'}], ...(state.notes ? [['Notes', {tab: 'notes'}]] : []), ['Search', {tab: 'find'}], ...state.views.map(v => [v.name, {tab: 'view', name: v.name}])]
  const here = to => to.tab === current.tab && to.name === current.name
  $('tabs').replaceChildren(...all.map(([label, to]) => el('button', {className: to.tab === 'view' ? 'saved' : '', 'aria-current': here(to) && 'page', onclick: () => go(to)}, icon(to.tab), el('span', {}, label))))
}
async function go(to) {
  if (!await leave()) return
  current = to
  history.pushState(to, '', '#' + new URLSearchParams(Object.entries(to).filter(([, v]) => typeof v === 'string')))
  return act(show).then(() => scrollTo(0, 0))
}
async function show() {
  if (writing) return writing.refresh() // a note stays open while other things change
  const mine = ++turn
  tabs()
  const label = current.path?.split('/').pop().replace(/\.md$/, '') || current.name || {plan: 'Plan', notes: 'Notes', find: 'Search'}[current.tab]
  document.title = label + ' · Chronicle'
  $('fab').hidden = ['notes', 'plan'].includes(current.tab) // the plan has its own box to type in
  document.body.classList.toggle('wide', current.tab === 'plan' || (current.tab === 'notes' && roomy.matches))
  const slow = setTimeout(() => document.body.classList.add('loading'), 250)
  let parts
  try { parts = await screens[current.tab]() } finally { clearTimeout(slow); if (mine === turn) document.body.classList.remove('loading') }
  if (mine === turn) place(parts) // a newer request wins
}
// Put a screen on the page without losing the cursor of someone who is typing
function place(parts) {
  const was = document.activeElement?.dataset?.key, [a, b] = was ? [document.activeElement.selectionStart, document.activeElement.selectionEnd] : []
  const rolled = [...document.querySelectorAll('[data-scroll]')].map(x => [x.dataset.scroll, x.scrollTop])
  plan.drawing(true)
  $('view').replaceChildren(...parts.flat(3).filter(Boolean))
  plan.drawing(false)
  for (const [name, y] of rolled) { const x = document.querySelector(`[data-scroll="${name}"]`); if (x) x.scrollTop = y }
  const again = was && [...document.querySelectorAll('[data-key]')].find(x => x.dataset.key === was)
  if (again) { again.focus({preventScroll: true}); again.setSelectionRange(a, b) }
}
plan.onPlace(place)
async function refresh() { state = await api('state'); today = state.today; $('add-event').hidden = !state.event_calendars.length; $('add-list').replaceChildren(...state.lists.map(x => el('option', {selected: x === state.default_list}, x))) }

addEventListener('popstate', async e => {
  if (!await leave()) return history.pushState(current, '', '#' + new URLSearchParams({tab: 'notes', path: current.path}))
  current = screens[e.state?.tab] ? {...e.state, editing: false} : {tab: 'plan'}
  act(show)
})
addEventListener('beforeunload', e => { if (writing?.dirty() || hasDrafts()) e.preventDefault() })
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { if (writing) act(writing.save) } else if (!$('edit').open && !$('adding').open) act(show)
})
$('add-day').addEventListener('input', () => quickDays())
function quickDays() {
  const day = $('add-day').value, weekday = n => new Date(addDays(today, n) + 'T12:00Z').toLocaleDateString('en-US', {weekday: 'short', timeZone: 'UTC'})
  $('add-days').replaceChildren(...['Today', 'Tomorrow', 2, 3, 4, 5, 6].map((x, n) => {
    const to = addDays(today, n)
    return el('button', {type: 'button', className: 'tag', 'aria-pressed': String(day === to), onclick: () => { $('add-day').value = day === to ? '' : to; quickDays() }}, typeof x === 'string' ? x : weekday(n))
  }))
}
function openAdd() { quickDays(); $('adding').showModal(); $('add-title').focus() }
$('fab').append(icon('plus')); $('new').append(icon('plus'))
for (const id of ['fab', 'new']) $(id).addEventListener('click', openAdd)
// A click beside a dialog closes it, unless something in it was changed. What was typed to add stays.
$('edit').addEventListener('input', () => $('edit').dataset.changed = '1')
$('edit').addEventListener('close', () => delete $('edit').dataset.changed)
for (const box of [$('adding'), $('edit')]) box.addEventListener('mousedown', e => {
  const b = box.getBoundingClientRect(), beside = e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom
  if (e.target === box && beside && !box.dataset.changed) { e.preventDefault(); box.close() }
})
// The empty part of a row opens it too
document.addEventListener('click', e => { if (!e.target.closest('button,a,input') && !String(getSelection())) e.target.closest('.row')?.querySelector('.open')?.click() })
roomy.addEventListener('change', async () => { if (await leave()) act(show) })

// --- keyboard ---
const CMD = /Mac|iP/.test(navigator.platform) ? '⌘' : 'Ctrl+'
const SHORTCUTS = [['N', 'Add something'], ['/ or ' + CMD + 'K', 'Search everything'], ['1 2 3 …', 'Go to a view, from the top'], ['T', 'Go to today in the plan'], ['E', 'Type in the open note'], [CMD + 'B / I', 'Bold or italic in a note'], [CMD + 'S', 'Save the note now'], [CMD + 'Enter', 'Save a reminder or event'], ['Esc', 'Close, or stop typing in a note'], ['?', 'Show this list']]
function shortcuts() {
  $('edit').replaceChildren(el('form', {method: 'dialog'}, el('h2', {}, 'Keyboard shortcuts'), el('dl', {}, SHORTCUTS.map(([k, what]) => [el('dt', {}, el('kbd', {}, k)), el('dd', {}, what)])), el('div', {className: 'ends'}, el('button', {type: 'button', className: 'signout', onclick: async () => { if (await leave()) $('logout').submit() }}, 'Sign out'), el('button', {className: 'primary'}, 'Close'))))
  $('edit').showModal()
}
$('keys').addEventListener('click', shortcuts)
async function search() { if (current.tab !== 'find') await go({tab: 'find'}); document.querySelector('[data-key="search"]')?.select() }
addEventListener('keydown', e => {
  const cmd = e.metaKey || e.ctrlKey, key = e.key.toLowerCase(), box = document.querySelector('dialog[open]')
  const run = f => { e.preventDefault(); f() }
  if (e.defaultPrevented) return // the note editor used it
  if (cmd && key === 'enter' && box) return run(() => box.querySelector('form').requestSubmit())
  if (cmd && key === 's' && writing) return run(() => act(writing.save))
  if (box) return
  if (cmd && key === 'k') return run(search)
  if (cmd || e.altKey || e.target.closest?.('input,textarea,select,[contenteditable=true]')) return key === 'escape' && writing ? e.target.blur() : undefined
  if (key === '/') run(search)
  else if (key === '?') run(shortcuts)
  else if (key === 'n') run(() => current.tab === 'plan' ? document.querySelector('.jot input').focus() : openAdd())
  else if (key === 't') run(async () => { if (current.tab !== 'plan') await go({tab: 'plan'}); document.querySelector('.day.now')?.scrollIntoView({block: 'center'}) })
  else if (key === 'e' && writing) run(writing.focus)
  else if (/^[1-9]$/.test(key)) document.querySelectorAll('#tabs button')[key - 1]?.click()
})
// Keep sheets above the on-screen keyboard
const fit = () => {
  const v = window.visualViewport, root = document.documentElement.style
  root.setProperty('--keys', Math.max(0, innerHeight - v.height - v.offsetTop) + 'px'); root.setProperty('--seen', v.height + 'px')
}
if (window.visualViewport) { visualViewport.addEventListener('resize', fit); visualViewport.addEventListener('scroll', fit); fit() }
$('add-event').addEventListener('click', () => { $('adding').close(); editEvent({title: $('add-title').value, day: $('add-day').value, clock: $('add-time').value}) })
$('add').addEventListener('submit', e => {
  e.preventDefault()
  act(async () => {
    const t = await api('task_add', {title: $('add-title').value, due: dueOf($('add-day').value, $('add-time').value) || null, list: $('add-list').value})
    $('add-title').value = $('add-day').value = $('add-time').value = ''
    quickDays(); $('adding').close()
    t.already_there ? toast('That reminder is already there') : toast('Added', true)
    await show()
  })
})

act(async () => {
  await refresh()
  const from = Object.fromEntries(new URLSearchParams(location.hash.slice(1)))
  if (screens[from.tab]) current = from
  history.replaceState(current, '')
  await show()
})
