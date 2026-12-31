import {quick, kinds, addDays, dayFirst} from './quick.js'
import {LINK, linksIn, plain} from './link.js'

const MOST = 26
const CHUNK = 4 // weeks per request; scrolling down asks for more
const typed = {}, drafts = {}, forced = {} // half-written lines and texts, kept when the page redraws
let from = 0, chunks = 1, dragged = null, watcher, busy = Promise.resolve(), waiting = 0, loading = false

let showDone = false
try { showDone = localStorage.getItem('plan-done') === '1' } catch { /* no storage: hidden */ }

export const hasDrafts = () => Object.values(drafts).some(d => d.text !== d.old)
export const reset = () => { from = 0; chunks = 1 }

// Text with links: https://..., [words](https://...) and Obsidian's [[note]]
export function rich(el, go, text) {
  const out = [], find = /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)|(https?:\/\/[^\s)]+)|\[\[([^\]]+)\]\]/g
  let at = 0
  for (const m of text.matchAll(find)) {
    out.push(text.slice(at, m.index))
    out.push(m[4] ? el('a', {href: '#', onclick: e => { e.preventDefault(); go({tab: 'notes', path: m[4].split(/[|#]/)[0]}) }}, m[4].split('|').pop())
      : el('a', {href: m[2] || m[3], target: '_blank', rel: 'noopener'}, m[1] || m[3].replace(/^https?:\/\/(www\.)?/, '').slice(0, 40)))
    at = m.index + m[0].length
  }
  return [...out, text.slice(at)]
}

export async function move(api, item, day) {
  if (item.start) {
    if (!day) throw new Error('An event needs a day. Make it a to-do to keep it in Someday.')
    return api('event_update', {id: item.id, start: day + (item.timed ? item.start.slice(10, 16) : '')})
  }
  return api('task_update', {id: item.id, due: day ? day + (item.timed ? item.due.slice(10, 16) : '') : ''})
}

const idOf = x => x.id || `${x.title} ${x.start}`
const dayOf = x => (x.start || x.due || '').slice(0, 10)
function put(ids, id, after) {
  const out = ids.filter(x => x !== id), n = after === '' ? 0 : out.indexOf(after) + 1 || out.length
  return [...out.slice(0, n), id, ...out.slice(n)]
}

export function planScreen({el, api, act, toast, go, show, getState, taskRow, eventRow, attach}) {
  const nice = (day, o) => new Date(day + 'T12:00Z').toLocaleDateString('en-US', {timeZone: 'UTC', ...o})
  const clock = t => { const [h, m] = t.split(':'); return `${h % 12 || 12}:${m} ${h < 12 ? 'AM' : 'PM'}` }

  // --- typing a line ---
  function guess(key, line) {
    const [day, text] = key === 'someday' ? dayFirst(line, getState().today) : [key, line]
    const links = linksIn(text), bare = text.replace(LINK, ' ').replace(/\s+/g, ' ').trim()
    const q = bare ? quick(bare) : {kind: 'text', title: links.map(plain).join(', '), time: null, end: null}
    q.notes = links.join('\n')
    q.raw = text.replace(/^(?:[-*•]\s*(?:\[[ xX]?\]\s*)?|!\s*)/, '')
    if (q.kind === 'event' && !getState().event_calendars.length) q.kind = 'task'
    let order = kinds(q).filter(k => (k !== 'event' || (getState().event_calendars.length && day)) && (k !== 'text' || day || getState().notes))
    q.day = day
    if (!day) { q.time = null; if (q.kind === 'event') q.kind = 'task'; order = order[0] === 'event' ? ['task', 'text'] : order }
    q.kind = order[(forced[key] || 0) % order.length]
    return {...q, more: order.length > 1}
  }
  const says = q => (key => key ? key + ' · ' : '')(q.jot && q.day ? nice(q.day, {weekday: 'short', month: 'short', day: 'numeric'}) : '') + (q.kind === 'text' ? 'Text' : (q.kind === 'event' ? 'Event' : 'To-do') + (q.time ? ' ' + clock(q.time) + (q.end && q.kind === 'event' ? '–' + clock(q.end) : q.kind === 'task' ? ' with alert' : '') : q.kind === 'event' ? ' all day' : ''))

  function send(q) {
    const day = q.day
    if (q.kind === 'text') return day ? api('plan_text', {kind: 'day', date: day, text: q.raw, append: true}) : api('jot', {text: q.raw})
    if (q.kind === 'event') return api('event_add', {title: q.title, start: day + (q.time ? 'T' + q.time : ''), end: q.end ? day + 'T' + q.end : null, notes: q.notes || null})
    return api('task_add', {title: q.title, due: day ? day + (q.time ? 'T' + q.time : '') : null, notes: q.notes || ''})
  }
  // The line for adding to a day takes no room until it is asked for, and goes again when left empty
  let adding = null
  const begin = box => { const form = box.querySelector('.line'); adding = box.dataset.day; form.classList.add('on'); form.querySelector('input').focus() }
  function line(day) {
    const key = day || 'someday'
    const chip = el('button', {className: 'kind', type: 'button', title: 'Change what this is', onmousedown: e => e.preventDefault(), onclick: () => { forced[key] = (forced[key] || 0) + 1; hint(); input.focus() }})
    const hint = () => { const t = input.value.trim(); chip.hidden = !t; if (t) chip.textContent = says({...guess(key, t), jot: !day}) + ' ⇄' }
    const input = el('input', {'data-key': 'line ' + key, value: typed[key] || '', placeholder: day ? 'Add…' : matchMedia('(min-width: 721px)').matches ? 'Jot anything… “call plumber”, “fri bagels”, “tomorrow 5:30 dinner”' : 'Jot anything… “fri bagels”', 'aria-label': day ? 'Add to ' + nice(day, {weekday: 'long', month: 'long', day: 'numeric'}) : 'Jot anything',
      enterkeyhint: 'enter', oninput: () => { typed[key] = input.value; if (!input.value) forced[key] = 0; hint() },
      onpaste: e => {
        const lines = e.clipboardData.getData('text').split('\n').filter(x => x.trim())
        if (lines.length < 2) return
        e.preventDefault()
        if (confirm(`Add these ${lines.length} lines here?`)) lines.forEach(x => add(x, false))
      }})
    const link = attach(input)
    const add = (text, own = true) => {
      if (!own) forced[key] = 0
      const q = guess(key, text)
      const ghost = el('div', {className: 'row ghost'}, el('span'), q.title)
      form.before(ghost)
      waiting++
      busy = busy.then(async () => {
        try {
          const made = await send(q)
          toast(made?.already_there ? 'That is already there' : (q.kind === 'text' ? (q.day ? 'Text' : 'Saved in the note Jots') : q.kind === 'event' ? 'Event' : 'To-do') + (q.kind === 'text' && !q.day ? '' : day ? ' added' : q.day ? ' added to ' + nice(q.day, {weekday: 'long', month: 'short', day: 'numeric'}) : ' added to Someday'), q.kind !== 'text' && !made?.already_there)
        } catch (e) { ghost.remove(); if (!typed[key]) typed[key] = input.value = text; toast(e.message) }
        if (!--waiting) await act(show) // one redraw after a quick run of lines
      })
    }
    const form = el('form', {className: 'line' + (!day || adding === day || typed[key] ? ' on' : ''), autocomplete: 'off', onsubmit: e => {
      e.preventDefault()
      const text = input.value.trim()
      if (!text) return
      add(text)
      typed[key] = input.value = ''; forced[key] = 0; hint()
    }}, input, link, chip)
    if (day) input.addEventListener('blur', () => setTimeout(() => { // later, so that a click just made still lands
      if (input.isConnected && !input.value && document.activeElement !== input) { form.classList.remove('on'); if (adding === day) adding = null }
    }, 200))
    hint()
    return form
  }

  // --- the free text of a week or day ---
  function words(kind, day, text, empty) {
    const key = kind + ' ' + day
    if (drafts[key]) {
      const d = drafts[key]
      const area = el('textarea', {'data-key': key, value: d.text, rows: Math.max(2, d.text.split('\n').length), 'aria-label': `Text for ${kind === 'week' ? 'the week of ' : ''}${day}`,
        oninput: () => { d.text = area.value; area.rows = Math.max(2, d.text.split('\n').length) },
        onkeydown: e => { if (e.key === 'Escape' || (e.key === 'Enter' && (e.metaKey || e.ctrlKey))) { e.preventDefault(); area.blur() } },
        onblur: () => { if (!drawing && !d.saving && drafts[key] === d) save() } }) // a redraw that takes the box away is not leaving it
      attach(area)
      const save = () => act(async () => {
        d.saving = true
        try {
          if (d.text.trim() !== d.old.trim()) await api('plan_text', {kind, date: day, text: d.text, old: d.old})
          delete drafts[key]
        } catch (e) {
          // Changed elsewhere, such as by an assistant: show both versions, lose neither
          const w = (await api('plan', {start: day, weeks: 1})).weeks[0], now = kind === 'week' ? w.text : w.days.find(x => x.date === day).text
          if (now.trim() === d.old.trim()) throw e
          d.text = now + '\n' + d.text; d.old = now
          toast('This was also changed somewhere else. Both versions are here: tidy up, then tap outside.')
        } finally { d.saving = false }
        await show()
      })
      return area
    }
    const open = e => { if (e.target.closest('a')) return; drafts[key] = {text, old: text}; act(async () => { await draw(); document.querySelector(`[data-key="${key}"]`)?.focus() }) }
    return el('div', {className: 'words' + (text ? '' : ' blank'), role: 'button', tabIndex: 0, onclick: open, onkeydown: e => { if (e.key === 'Enter' && e.target === e.currentTarget) { e.preventDefault(); open(e) } }}, text ? rich(el, go, text) : empty)
  }

  // --- dragging ---
  const findDay = day => last.flatMap(c => c.weeks).flatMap(w => w.days).find(d => d.date === day)
  const orderOf = day => day ? findDay(day)?.order || [] : last[0].someday.map(t => t.id)
  function setOrder(day, ids) {
    if (!day) last[0].someday.sort((a, b) => ids.indexOf(a.id) - ids.indexOf(b.id))
    else if (findDay(day)) findDay(day).order = ids
    return api('day_order', {date: day || 'someday', ids})
  }
  // Show the new order at once, then save it
  const arrange = (day, ids) => act(async () => { const saved = setOrder(day, ids); await draw(); try { await saved } catch (e) { await show(); throw e } })
  const shown = day => { const d = findDay(day); return orderOf(day).filter(id => id === 'text' ? d?.text : showDone || !d?.tasks.some(t => t.id === id && t.done)) }
  function nudge(item, by) {
    const day = dayOf(item), ids = shown(day), n = ids.indexOf(idOf(item)), to = n + by
    if (n < 0 || to < 0 || to >= ids.length) return
    ;[ids[n], ids[to]] = [ids[to], ids[n]]
    arrange(day, [...ids, ...orderOf(day).filter(id => !ids.includes(id))])
  }
  const canMove = x => !x.repeats && (x.start ? x.editable : true)
  function drag(row, item) {
    row.dataset.id = idOf(item)
    row.draggable = true
    row.addEventListener('dragstart', e => { dragged = item; e.dataTransfer.setData('text/plain', item.title); e.dataTransfer.effectAllowed = 'move'; row.classList.add('moving') })
    row.addEventListener('dragend', () => { dragged = null; row.classList.remove('moving') })
    return row
  }
  function drop(box, day) {
    const rows = () => [...box.querySelectorAll('[data-id]')]
    const above = y => rows().filter(r => { const b = r.getBoundingClientRect(); return b.top + b.height / 2 < y })
    const clear = () => { box.classList.remove('over'); rows().forEach(r => r.classList.remove('mark-below', 'mark-above')) }
    box.addEventListener('dragover', e => {
      if (!dragged || (dragged.words && dragged.day !== day)) return
      e.preventDefault(); clear(); box.classList.add('over')
      const up = above(e.clientY)
      if (up.length) up.at(-1).classList.add('mark-below'); else rows()[0]?.classList.add('mark-above')
    })
    box.addEventListener('dragleave', e => { if (!box.contains(e.relatedTarget)) clear() })
    box.addEventListener('drop', e => {
      const item = dragged
      if (!item) return
      e.preventDefault(); clear()
      const id = idOf(item), after = above(e.clientY).at(-1)?.dataset.id ?? ''
      if (after === id) return
      if (item.words || dayOf(item) === day) return arrange(day, put(orderOf(day), id, after))
      act(async () => {
        if (!canMove(item)) throw new Error(item.start ? 'Move this one in Google Calendar.' : 'This repeats, so change its date in Apple Reminders.')
        await move(api, item, day)
        await setOrder(day, put(orderOf(day), id, after))
        toast('Moved', true); await show()
      })
    })
    return box
  }

  // --- drawing ---
  let last // the newest answers, to redraw without asking again
  function dayRows(d) {
    const nodes = Object.fromEntries([...d.events.map(e => [idOf(e), () => drag(eventRow(e, d.date), e)]), ...d.tasks.filter(t => showDone || !t.done).map(t => [t.id, () => drag(taskRow(t, true), t)])])
    if (drafts['day ' + d.date]) nodes.text = () => words('day', d.date, d.text)
    else if (d.text) nodes.text = () => drag(words('day', d.date, d.text), {id: 'text', title: d.text, words: true, day: d.date})
    return [...d.order.filter(id => nodes[id]).map(id => nodes[id]()), line(d.date)]
  }
  // A click on any empty part of a day starts a new line
  const write = e => { if (!e.target.closest('.row,.words,.line,textarea,.pick') && !String(getSelection())) begin(e.currentTarget) }
  const dayBox = (d, today) => drop(el('section', {className: 'day' + (d.date === today ? ' now' : d.date < today ? ' past' : ''), 'data-day': d.date, onclick: write},
    el('h3', {}, nice(d.date, {weekday: 'short'}), ' ', el('span', {}, nice(d.date, {month: 'short', day: 'numeric'})),
      el('button', {className: 'plus', type: 'button', 'aria-label': 'Add to ' + nice(d.date, {weekday: 'long', month: 'long', day: 'numeric'}), title: 'Add to this day'}, '+'), d.date === today && el('em', {}, 'Today')),
    el('div', {className: 'body'}, dayRows(d))), d.date)

  function weekBox(w, today, textWorks) {
    const past = w.days.filter(d => d.date < today), rest = w.days.filter(d => d.date >= today)
    return el('article', {className: 'week'}, el('header', {}, el('h2', {}, 'Week of ' + nice(w.start, {month: 'long', day: 'numeric'}) + (w.start.slice(0, 4) !== today.slice(0, 4) ? ', ' + w.start.slice(0, 4) : ''))),
      textWorks && words('week', w.start, w.text, 'What is this week about?'),
      w.long.length > 0 && el('div', {className: 'bits'}, w.long.map(e => el(e.link ? 'a' : 'span', {className: 'band', ...(e.link ? {href: e.link, target: '_blank', rel: 'noopener'} : {})}, e.title, el('small', {}, ' ' + nice(e.start.slice(0, 10), {month: 'numeric', day: 'numeric'}) + '–' + nice(e.end.slice(0, 10), {month: 'numeric', day: 'numeric'}))))),
      past.length > 0 && (rest.length ? el('details', {className: 'before'}, el('summary', {}, 'Earlier this week'), past.map(d => dayBox(d, today))) : past.map(d => dayBox(d, today))),
      rest.map(d => dayBox(d, today)))
  }

  function side(p) {
    const wide = matchMedia('(min-width: 1000px)').matches
    return el('aside', {}, drop(el('details', {open: wide || keepOpen(), ontoggle: e => { sideOpen = e.target.open }}, el('summary', {}, 'Someday', el('small', {}, ' ' + p.someday.length)), p.someday.map(t => drag(taskRow(t, true), t))), ''),
      el('details', {open: wide}, el('summary', {}, 'Notes'), p.pinned.map(path => el('button', {className: 'file', onclick: () => go({tab: 'notes', path})}, path.replace(/\.md$/, '').split('/').pop())),
        el('button', {className: 'file quiet', onclick: () => go({tab: 'notes'})}, 'All notes')))
  }
  let sideOpen
  const keepOpen = () => sideOpen ?? false

  const start = (today, n) => addDays(today, 7 * CHUNK * n)
  async function load() {
    const today = getState().today
    last = [await api('plan', {start: start(today, from), weeks: CHUNK * chunks})] // one request, however far it was scrolled
    getState().today = last[0].today
  }
  function parts() {
    const p = last[0], weeks = el('div', {className: 'weeks'}, last.flatMap(c => c.weeks).map(w => weekBox(w, p.today, p.text_works)))
    const end = el('p', {className: 'quiet', id: 'plan-end'}, 'Loading more…')
    watcher?.disconnect()
    watcher = new IntersectionObserver(async seen => {
      if (!seen[0].isIntersecting || loading || !end.isConnected) return
      if (chunks >= MOST) { end.textContent = 'That is two years.'; return }
      loading = true
      try {
        const next = await api('plan', {start: start(p.today, from + chunks), weeks: CHUNK})
        if (!end.isConnected) return
        chunks++; last.push(next)
        weeks.append(...next.weeks.map(w => weekBox(w, p.today, p.text_works)))
        watcher.unobserve(end); watcher.observe(end) // look again: a tall screen may need another
      } catch (e) { end.textContent = e.message + ' Scroll up and down to try again.' } finally { loading = false }
    }, {rootMargin: '900px'})
    watcher.observe(end)
    return [el('div', {className: 'plan'}, el('header', {className: 'top'}, el('h1', {}, 'Plan'), 
      el('button', {className: 'tag', 'aria-pressed': String(showDone), onclick: () => { showDone = !showDone; try { localStorage.setItem('plan-done', showDone ? '1' : '0') } catch { /* only for now */ } act(draw) }}, 'Show done'),
      el('button', {onclick: () => { from--; chunks = Math.min(chunks + 1, MOST); act(show) }}, 'Earlier'), from < 0 && el('button', {onclick: () => document.querySelector('.day.now')?.scrollIntoView({behavior: 'smooth', block: 'center'})}, 'Today')), el('div', {className: 'jot'}, line('')), side(p), el('div', {className: 'main'},
      p.left_over.length > 0 && el('section', {className: 'left'}, el('h2', {className: 'late'}, 'Left over'), p.left_over.map(t => drag(taskRow(t), t))), weeks, end))]
  }
  let drawing = false
  let place // set by the app: puts the parts on the page and keeps the cursor
  const draw = async () => place(parts())
  const canNudge = item => !!last && shown(dayOf(item)).includes(idOf(item))
  return {nudge, canNudge, onPlace: f => place = f, drawing: on => drawing = on, async screen() { await load(); return parts() }, unread: () => last[0]}
}
