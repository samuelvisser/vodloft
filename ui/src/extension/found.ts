/**
 * The media the extension finds on a page besides the page itself: the players, video and audio a page embeds, links
 * to media on other sites, and, when the user turned it on, the streams and files the page plays. The popup asks VODLoft
 * which of the links and players are on a Site it knows; streams and files go to Quick download as they are.
 */
import {ext} from './browser'

export type FoundKind =
    /** An HLS or DASH stream, or a video or audio file, the page played: found by watching its requests. */
    | 'stream'
    /** A video or audio element of the page. */
    | 'file'
    /** A player the page embeds, such as a YouTube video in an iframe. */
    | 'player'
    /** A link on the page to media on another site. */
    | 'link'

export type FoundMedia = {
    url: string
    kind: FoundKind
    /** What it is, such as HLS stream or MP4 file. */
    label: string
    /** The title the page gives it, where it gives one. */
    title?: string
    sizeBytes?: number
}

/** The most media kept for one tab: a page that plays many short clips should not grow the list without end. */
const MOST_PER_TAB = 30
const FIND_EVERYWHERE_KEY = 'findEverywhere'
const foundKey = (tabId: number) => `found:${tabId}`

/** Whether the extension watches every page for the streams and files it plays. Off until the user turns it on. */
export async function findsEverywhere(): Promise<boolean> {
    const {[FIND_EVERYWHERE_KEY]: value} = await ext.storage.local.get(FIND_EVERYWHERE_KEY)
    return value === true
}

export async function setFindsEverywhere(value: boolean): Promise<void> {
    await ext.storage.local.set({[FIND_EVERYWHERE_KEY]: value})
}

/** The streams and files found on the tab since it last loaded a page. Kept for the browser session only. */
export async function streamsOn(tabId: number): Promise<FoundMedia[]> {
    const key = foundKey(tabId)
    const {[key]: found} = await ext.storage.session.get(key)
    return Array.isArray(found) ? found : []
}

/** Adds what a request of the tab turned out to be; false when the tab already had it. */
export async function addStream(tabId: number, media: FoundMedia): Promise<FoundMedia[] | null> {
    const found = await streamsOn(tabId)
    if (found.some((known) => sameMedia(known.url, media.url))) return null
    const next = [media, ...found].slice(0, MOST_PER_TAB)
    await ext.storage.session.set({[foundKey(tabId)]: next})
    return next
}

export async function forgetStreams(tabId: number): Promise<void> {
    await ext.storage.session.remove(foundKey(tabId))
}

/** A stream asked for again with a fresh token is the same stream: only its address without the query counts. */
export function sameMedia(a: string, b: string): boolean {
    const bare = (url: string) => { try { const parsed = new URL(url); return parsed.origin + parsed.pathname } catch { return url } }
    return bare(a) === bare(b)
}

const STREAM_TYPES: [RegExp, string][] = [
    [/mpegurl/i, 'HLS stream'],
    [/dash\+xml/i, 'DASH stream'],
]
const STREAM_EXTENSIONS: [RegExp, string][] = [
    [/\.m3u8$/i, 'HLS stream'],
    [/\.mpd$/i, 'DASH stream'],
    [/\.(mp4|m4v|mov)$/i, 'MP4 file'],
    [/\.webm$/i, 'WebM file'],
    [/\.mkv$/i, 'MKV file'],
    [/\.(mp3)$/i, 'MP3 file'],
    [/\.(m4a)$/i, 'M4A file'],
    [/\.(ogg|oga|opus)$/i, 'Ogg file'],
    [/\.(flac)$/i, 'FLAC file'],
]
/** Smaller files are previews, sounds and ads rather than something to download. */
const SMALLEST_FILE = 1024 * 1024

/**
 * What a response the page received is, as a download: an HLS or DASH stream, or a whole video or audio file, or null
 * for anything else. The pieces a player fetches one after another (HLS segments, byte ranges) are not media of their
 * own: the stream they belong to is.
 */
export function streamOf(url: string, contentType: string | undefined, sizeBytes: number | undefined): Omit<FoundMedia, 'kind'> | null {
    let path: string
    try {
        const parsed = new URL(url)
        if (!/^https?:$/.test(parsed.protocol)) return null
        if (/[?&](range|bytestart|byterange)=/i.test(parsed.search) || /\/range\/\d/.test(parsed.pathname)) return null
        path = parsed.pathname
    } catch {
        return null
    }
    const type = contentType?.split(';')[0].trim().toLowerCase() ?? ''
    for (const [pattern, label] of STREAM_TYPES) if (pattern.test(type)) return {url, label}
    const byExtension = STREAM_EXTENSIONS.find(([pattern]) => pattern.test(path))
    if (byExtension && /stream/.test(byExtension[1])) return {url, label: byExtension[1]}
    const playable = /^(video|audio)\//.test(type) && type !== 'video/mp2t' && type !== 'video/iso.segment'
    if (!playable && !byExtension) return null
    if (sizeBytes !== undefined && sizeBytes < SMALLEST_FILE) return null
    if (sizeBytes === undefined && !byExtension) return null
    const label = byExtension?.[1] ?? `${type.split('/')[1].toUpperCase()} ${type.startsWith('audio') ? 'audio' : 'file'}`
    return {url, label, sizeBytes}
}

/**
 * Runs in the page, through the scripting API, when the popup opens: what the page embeds and links to. It must not use
 * anything from outside itself, as only its source is sent to the page.
 */
export function scanPage(): FoundMedia[] {
    const found: FoundMedia[] = []
    const seen = new Set<string>([location.href])
    const add = (address: string | null | undefined, kind: FoundKind, label: string, title?: string | null) => {
        if (!address || found.length >= 600) return
        let url: string
        try { url = new URL(address, location.href).href } catch { return }
        const named = title?.trim().replace(/\s+/g, ' ').slice(0, 140)
        if (!/^https?:/.test(url)) return
        if (seen.has(url)) {
            // Found twice, such as a player that is also the page's og:video: keep the first, with a title if one has it.
            const known = found.find((media) => media.url === url)
            if (known && !known.title && named) known.title = named
            return
        }
        seen.add(url)
        found.push({url, kind, label, ...(named ? {title: named} : {})})
    }
    for (const media of Array.from(document.querySelectorAll<HTMLMediaElement>('video, audio'))) {
        const source = media.currentSrc || media.src || media.querySelector('source')?.src
        // A player that feeds its element from a script (blob:) is found by its stream instead.
        if (source && !source.startsWith('blob:')) add(source, 'file', media.tagName === 'AUDIO' ? 'Audio of the page' : 'Video of the page', media.title)
    }
    for (const meta of Array.from(document.querySelectorAll<HTMLMetaElement>('meta[property^="og:video"]'))) {
        if (/^og:video(:url|:secure_url)?$/.test(meta.getAttribute('property') ?? '')) add(meta.content, 'player', 'Video of the page')
    }
    for (const frame of Array.from(document.querySelectorAll<HTMLIFrameElement>('iframe[src]'))) add(frame.src, 'player', 'Embedded player', frame.title)
    const here = location.hostname.replace(/^www\./, '')
    for (const link of Array.from(document.querySelectorAll<HTMLAnchorElement>('a[href]'))) {
        // Links within the site are its own navigation; media of other sites is what a page points to.
        if (link.hostname.replace(/^www\./, '') === here) continue
        // A site's front page, or its button to share this page, is no media.
        if (link.pathname === '/' || /^\/(share|sharer|intent)\b/.test(link.pathname)) continue
        add(link.href, 'link', 'Link on the page', link.textContent || link.title)
    }
    return found
}
