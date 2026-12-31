/** Where a chapter starts, as people write it: 1:02:03 for an hour in, 2:03 for two minutes in, with tenths or
 * thousandths after a point where it needs them. */
export function formatChapterTime(seconds: number, {long = false}: {long?: boolean} = {}): string {
    const millis = Math.round(seconds * 1000)
    const whole = Math.floor(millis / 1000)
    const fraction = millis % 1000
    const hours = Math.floor(whole / 3600)
    const minutes = Math.floor((whole % 3600) / 60)
    const rest = whole % 60
    const tail = fraction ? `.${String(fraction).padStart(3, '0').replace(/0+$/, '')}` : ''
    const secondsText = `${String(rest).padStart(2, '0')}${tail}`
    if (hours > 0 || long) return `${hours}:${String(minutes).padStart(2, '0')}:${secondsText}`
    return `${minutes}:${secondsText}`
}

/** The seconds a chapter time stands for: 1:02:03, 2:03 or 45, each with an optional fraction; null when it is not
 * a time. Minutes and seconds after the first part stay below 60. */
export function parseChapterTime(text: string): number | null {
    const trimmed = text.trim()
    if (!/^\d+(:\d{1,2}){0,2}([.,]\d{1,3})?$/.test(trimmed)) return null
    const [clock, fraction = ''] = trimmed.split(/[.,]/)
    const parts = clock.split(':').map(Number)
    if (parts.slice(1).some((part) => part >= 60)) return null
    const seconds = parts.reduce((total, part) => total * 60 + part, 0)
    return fraction ? seconds + Number(`0.${fraction}`) : seconds
}
