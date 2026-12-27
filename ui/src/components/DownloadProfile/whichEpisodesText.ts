/**
 * The sentences of Which episodes. Each filter reads as a sentence, with the
 * values that matter in bold.
 */
import {describeMatch} from '../RegexEditor/regexModel'
import {collectionWords, type CollectionWords, type Noun} from '../../lib/collectionWords'
import {isDateLine, splitIgnoreCase, type FilterLike} from './episodeFilters'

/** A piece of a sentence; strong pieces are the values you chose. */
export type Part = {text: string; strong?: boolean; code?: boolean}

/** What the filters decide: what a Download Profile downloads, or what a stream profile offers. */
export type FilterPurpose = 'download' | 'stream'

/** "download" or "offer", as the sentences of a purpose read. */
const VERBS: Record<FilterPurpose, string> = {download: 'download', stream: 'offer'}

function actionWords(action: string, purpose: FilterPurpose): string {
    if (action === 'only') return `Only ${VERBS[purpose]} if the`
    return action === 'keep' ? 'Keep if the' : 'Skip if the'
}

const UNITS: Array<[number, string]> = [[86_400, 'day'], [3_600, 'hour'], [60, 'minute'], [1, 'second']]

/** An episode's length in short, such as "1 h 4 min" or "45 sec". */
export function formatRunningTime(seconds: number): string {
    const total = Math.max(0, Math.round(seconds))
    if (total < 60) return `${total} sec`
    const allMinutes = Math.round(total / 60)
    const hours = Math.floor(allMinutes / 60)
    const minutes = allMinutes % 60
    if (!hours) return `${minutes} min`
    return minutes ? `${hours} h ${minutes} min` : `${hours} h`
}

/** A length in seconds as words, such as "1 hour 30 minutes". */
export function formatDuration(seconds: number): string {
    let rest = Math.max(0, Math.round(seconds))
    const words: string[] = []
    for (const [size, unit] of UNITS) {
        const amount = Math.floor(rest / size)
        if (amount > 0) {
            words.push(`${amount} ${unit}${amount === 1 ? '' : 's'}`)
            rest -= amount * size
        }
    }
    return words.length ? words.join(' ') : '0 seconds'
}

/** Whether a filter says enough to count which episodes it leaves out. */
export function filterComplete(filter: FilterLike): boolean {
    if (filter.field === 'types') return !!filter.episodeTypes?.length
    if (filter.field === 'seasons') return !!filter.seasonSlugs?.length || !!filter.includeUpcoming
    if (filter.field === 'duration') return !!filter.durationSeconds && !!filter.durationOperator
    if (filter.field === 'unplayable') return true
    if (filter.field === 'published') return !!filter.days || !!filter.count || !!filter.startingFrom || !!filter.until
    if (filter.field === 'downloaded') return !!filter.days
    return !!splitIgnoreCase(filter.pattern).pattern
}

function plural(amount: number, unit: string): string {
    return `${amount} ${unit}${amount === 1 ? '' : 's'}`
}

function sinceDays(days: number, today: Date): string {
    const since = new Date(today)
    since.setHours(0, 0, 0, 0)
    since.setDate(since.getDate() - days)
    return shortDate(since)
}

/** What a collection calls its seasons and episodes, as far as the sentences need them. */
export type SentenceWords = Pick<CollectionWords, 'season' | 'episode'>

/** A date line: "Only download the latest 25 episodes, and delete older ones". */
function dateLineSentence(
    filter: FilterLike, deleteOlder: boolean, today: Date, episode: Pick<Noun, 'singular' | 'plural'>, purpose: FilterPurpose,
): Part[] {
    const only = filter.action === 'only'
    const days = filter.days ?? 0
    if (filter.field === 'downloaded') {
        if (!only) return [{text: 'Keep downloads for '}, {text: days ? plural(days, 'day') : '…', strong: true}, {text: ' after downloading'}]
        const parts: Part[] = [
            {text: `Only download ${episode.plural} published in the `},
            {text: days ? `last ${plural(days, 'day')}` : 'last … days', strong: true},
        ]
        if (days && deleteOlder) parts.push({text: `, and delete them ${plural(days, 'day')} after downloading`})
        return parts
    }
    const lead = only ? `Only ${VERBS[purpose]} ` : 'Keep '
    if (filter.count) {
        const parts: Part[] = [{text: `${lead}the `}, {text: `latest ${filter.count}`, strong: true}, {text: ` ${filter.count === 1 ? episode.singular : episode.plural}`}]
        if (only && deleteOlder) parts.push({text: ', and delete older ones'})
        return parts
    }
    if (days) {
        const parts: Part[] = [
            {text: `${lead}${episode.plural} published in the `},
            {text: `last ${plural(days, 'day')}`, strong: true},
            {text: ` (since ${sinceDays(days, today)})`},
        ]
        if (only && deleteOlder) parts.push({text: ', and delete them once they are older'})
        return parts
    }
    if (filter.until) {
        const until = {text: shortDate(new Date(`${filter.until}T00:00:00`)), strong: true}
        if (!filter.startingFrom) return [{text: `${lead}${episode.plural} published up to and including `}, until]
        return [
            {text: `${lead}${episode.plural} published from `}, {text: shortDate(new Date(`${filter.startingFrom}T00:00:00`)), strong: true},
            {text: ' up to and including '}, until,
        ]
    }
    if (filter.startingFrom) {
        return [{text: `${lead}${episode.plural} published since `}, {text: shortDate(new Date(`${filter.startingFrom}T00:00:00`)), strong: true}]
    }
    return [{text: `${lead}${episode.plural} published …`}]
}

/**
 * "Skip if the title contains the word “trailer”", with the regex itself at the end.
 * A date line also says whether it deletes, which the profile decides with deleteOlder.
 */
export function filterSentence(
    filter: FilterLike,
    typeLabel: (key: string) => string = (key) => key,
    seasonLabel: (slug: string) => string = (slug) => slug,
    deleteOlder = false,
    today: Date = new Date(),
    /** What the collection calls its seasons and episodes: albums and tracks in a Music collection. */
    words: SentenceWords = collectionWords(null),
    /** The slugs of every season of the collection, oldest first, when they are known. */
    allSeasonSlugs?: readonly string[],
    purpose: FilterPurpose = 'download',
): Part[] {
    const {season, episode} = words
    if (isDateLine(filter)) return dateLineSentence(filter, deleteOlder, today, episode, purpose)
    const lead = {text: `${actionWords(filter.action, purpose)} `}
    if (filter.field === 'seasons') return [lead, {text: season.singular, strong: true}, ...seasonsList(filter, seasonLabel, season, allSeasonSlugs)]
    if (filter.field === 'types') {
        const labels = (filter.episodeTypes ?? []).map(typeLabel)
        const parts: Part[] = [lead, {text: `${episode.singular} type`, strong: true}]
        if (!labels.length) return [...parts, {text: ' is …'}]
        return [...parts, {text: ' is '}, ...strongList(labels).flatMap((part) => (
            part.text === ' and ' ? [{text: ' or '}] : [part]
        ))]
    }
    if (filter.field === 'unplayable') return [lead, {text: 'formats', strong: true}, {text: ' are unplayable, such as with DRM'}]
    const parts: Part[] = [lead, {text: filter.field, strong: true}]
    if (filter.field === 'duration') {
        const operator = filter.durationOperator === 'longer' ? ' is longer than ' : ' is shorter than '
        parts.push({text: operator}, {text: filter.durationSeconds ? formatDuration(filter.durationSeconds) : '…', strong: true})
        return parts
    }
    const {pattern, ignoreCase} = splitIgnoreCase(filter.pattern)
    if (!pattern) {
        parts.push({text: ' matches …'})
        return parts
    }
    const described = describeMatch(pattern)
    parts.push({text: ` ${described ?? 'matches'}`})
    if (ignoreCase && described) parts.push({text: ', in any capitalisation'})
    parts.push({text: pattern, code: true})
    return parts
}

/** The most seasons a sentence names; the others are counted. */
const SEASONS_NAMED = 3

/**
 * What a seasons line picks: "is any of all albums or upcoming ones" when it picks every season, or else at most three
 * of them, newest first, then how many more: "is A, B, C, 4 more albums or upcoming albums".
 */
function seasonsList(
    filter: FilterLike,
    seasonLabel: (slug: string) => string,
    season: Pick<Noun, 'singular' | 'plural'>,
    allSeasonSlugs: readonly string[] | undefined,
): Part[] {
    const picked = filter.seasonSlugs ?? []
    const upcoming = !!filter.includeUpcoming
    if (allSeasonSlugs?.length && allSeasonSlugs.every((slug) => picked.includes(slug))) {
        const parts: Part[] = [{text: ' is any of '}, {text: `all ${season.plural}`, strong: true}]
        return upcoming ? [...parts, {text: ' or '}, {text: 'upcoming ones', strong: true}] : parts
    }
    if (!picked.length && !upcoming) return [{text: ' is …'}]
    // Newest first, as the list to pick from shows them; seasons the collection no longer has come last.
    const order = (slug: string) => {
        const index = allSeasonSlugs?.indexOf(slug) ?? -1
        return index < 0 ? Infinity : -index
    }
    const ordered = allSeasonSlugs?.length ? [...picked].sort((a, b) => order(a) - order(b)) : [...picked]
    const labels = ordered.slice(0, SEASONS_NAMED).map(seasonLabel)
    const more = ordered.length - labels.length
    if (more > 0) labels.push(`${more} more ${more === 1 ? season.singular : season.plural}`)
    if (upcoming) labels.push(`upcoming ${season.plural}`)
    return [{text: ' is '}, ...strongList(labels).map((part) => (part.text === ' and ' ? {text: ' or '} : part))]
}

export function plainText(parts: Part[]): string {
    return parts.filter((part) => !part.code).map((part) => part.text).join('').trim()
}

/** "Video and Livestream" */
export function joinAnd(items: string[]): string {
    if (items.length <= 1) return items.join('')
    return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`
}

function strongList(items: string[]): Part[] {
    const parts: Part[] = []
    items.forEach((item, index) => {
        if (index > 0) parts.push({text: index === items.length - 1 ? ' and ' : ', '})
        parts.push({text: item, strong: true})
    })
    return parts
}

function shortDate(date: Date): string {
    return date.toLocaleDateString(undefined, {day: 'numeric', month: 'short', year: 'numeric'})
}
