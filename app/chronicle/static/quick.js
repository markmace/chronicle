// What a typed line means. "run 5 mi" is a to-do, "5:30 dinner" or "dinner @ 5:30" an event,
// "- maybe the library" plain text, "! 9am call mom" or "remind me ..." a to-do that alerts.
const T = String.raw`~?(\d{1,2})(?::([0-5]\d))?\s*([ap]m?)?`
const LEAD = new RegExp(`^${T}(?:\\s*(?:-|–|to)\\s*${T})?(?:\\s*[:,–-]\\s*|\\s+)(\\S.*)$`, 'i')
const TAIL = new RegExp(`^(.*\\S)\\s*(?:@|\\bat\\s)\\s*${T}(?:\\s*(?:-|–|to)\\s*${T})?$`, 'i')
const two = n => String(n).padStart(2, '0')

function minutes(h, m, half) {
  h = +h; m = +(m || 0)
  if (h > 23 || (half && (h > 12 || h < 1))) return null
  if (half) h = h % 12 + (half[0].toLowerCase() === 'p' ? 12 : 0)
  else if (h >= 1 && h <= 7) h += 12 // nobody plans dinner for 5:30 in the morning; write "am" for that
  return h * 60 + m
}
function times(h1, m1, a1, h2, m2, a2, sure) {
  if (!sure && !m1 && !a1 && !a2) return null // "5 mi" and "9 adults" are not times
  let start = minutes(h1, m1, a1 || a2), end = h2 ? minutes(h2, m2, a2) : null
  if (start == null || (h2 && end == null)) return null
  if (end != null && !a1 && a2 && start >= end) start = minutes(h1, m1, 'a')
  if (end != null && end <= start && !a2) end += 720
  if (end != null && (end <= start || end >= 1440)) end = null
  const text = t => t == null ? null : two(Math.floor(t / 60)) + ':' + two(t % 60)
  return {time: text(start), end: text(end)}
}

export function quick(line) {
  let text = line.trim(), alert = false
  const box = text.match(/^[-*]\s*\[[ xX]?\]\s*(.*)$/)
  if (box) text = box[1]
  else if (/^[-*•]\s*\S/.test(text)) return {kind: 'text', title: text.replace(/^[-*•]\s*/, ''), time: null, end: null}
  const ask = text.match(/^(?:!\s*|remind me (?:to )?)(.+)$/i)
  if (ask) { text = ask[1]; alert = true }
  let m = text.match(LEAD), when = m && times(...m.slice(1, 7))
  let title = when ? m[7] : text
  if (!when && (m = text.match(TAIL)) && (when = times(...m.slice(2, 8), true))) title = m[1]
  return {kind: when && !alert ? 'event' : 'task', title: title.replace(/[,;]$/, ''), time: when?.time ?? null, end: when?.end ?? null}
}

// A day at the start of a line: "fri bagels", "tomorrow 5:30 dinner", "1/5 call mom". Gives [day or null, the rest]
const DAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat']
export function dayFirst(text, today) {
  const m = text.match(/^((?:-\s+|!\s*)?)(?:on\s+)?(today|tonight|tomorrow|tmrw|(?:sun|mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?)(?:day)?|(\d{1,2})\/(\d{1,2}))(?:\s*[:,]\s*|\s+)(\S.*)$/i)
  if (!m) return [null, text]
  const word = m[2].toLowerCase(), rest = m[1] + m[5]
  if (m[3]) {
    const make = y => `${y}-${two(m[3])}-${two(m[4])}`, year = +today.slice(0, 4)
    const day = make(year) >= addDays(today, -60) ? make(year) : make(year + 1), real = new Date(day + 'T12:00Z')
    return isNaN(real) || real.toISOString().slice(0, 10) !== day ? [null, text] : [day, rest]
  }
  if (word === 'today' || word === 'tonight') return [today, rest]
  if (word[0] === 't' && 'tomorrow tmrw'.includes(word)) return [addDays(today, 1), rest]
  return [addDays(today, (DAYS.indexOf(word.slice(0, 3)) - new Date(today + 'T12:00Z').getUTCDay() + 7) % 7), rest]
}

// The other things the same line could be, in the order a tap goes through them
export const kinds = q => q.kind === 'event' ? ['event', 'task', 'text'] : q.kind === 'task' ? ['task', 'text', 'event'] : ['text', 'task', 'event']

export function addDays(day, n) {
  const d = new Date(day + 'T12:00Z')
  d.setUTCDate(d.getUTCDate() + n)
  return d.toISOString().slice(0, 10)
}
