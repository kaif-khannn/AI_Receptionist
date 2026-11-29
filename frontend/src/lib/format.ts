// Display helpers. Times are shown in UK time, as the businesses are UK-based.
const TZ = 'Europe/London'

export const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']

export function dateTime(iso: string): string {
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: TZ,
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(iso))
}

export function time(iso: string): string {
  return new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hour: '2-digit', minute: '2-digit' }).format(
    new Date(iso),
  )
}

export function relative(iso: string): string {
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  return dateTime(iso)
}

export function duration(seconds: number | null): string {
  if (seconds === null) return '-'
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return m ? `${m}m ${s}s` : `${s}s`
}

/** "+447400123456" -> "07400 123456"; London 020 numbers as "020 7946 0958". */
export function phone(e164: string | null | undefined): string {
  if (!e164) return 'withheld'
  if (!e164.startsWith('+44')) return e164
  const national = '0' + e164.slice(3)
  if (national.startsWith('02') && national.length === 11) {
    return `${national.slice(0, 3)} ${national.slice(3, 7)} ${national.slice(7)}`
  }
  return national.length === 11 ? `${national.slice(0, 5)} ${national.slice(5)}` : national
}

export function hhmm(t: string): string {
  return t.slice(0, 5)
}

export function label(value: string | null | undefined): string {
  if (!value) return '-'
  const text = value.replace(/[_.-]+/g, ' ').trim()
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export function pounds(minor: number | null): string {
  if (minor === null) return ''
  return (minor / 100).toFixed(2).replace(/\.00$/, '')
}
