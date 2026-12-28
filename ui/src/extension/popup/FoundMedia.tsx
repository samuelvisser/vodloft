import {useEffect, useState} from 'react'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {faIcon} from '../../icons/faIcon'
import {can} from '../../lib/access'
import {apiJson} from '../../lib/api'
import {fetchQuickDownloadOptions, type QuickDownloadSettingsForUser} from '../../lib/quickDownloads'
import type {QuickDownloadOptions} from '../../types/schemas/quick_download'
import {formatBytes} from '../../utils/formatting'
import {ext, messageOf} from '../browser'
import {ALL_SITES} from '../cookies'
import {findsEverywhere, sameMedia, scanPage, setFindsEverywhere, streamsOn, type FoundMedia as Found} from '../found'
import QuickDownloadForm from './QuickDownloadForm'

/** How many are listed before "Show all": a page full of links should not push the queue out of sight. */
const FIRST_SHOWN = 6

/** What the page embeds and links to, looked at in the page itself; nothing where the browser does not let it. */
async function scanned(tabId: number): Promise<Found[]> {
    try {
        const [result] = await ext.scripting.executeScript({target: {tabId}, func: scanPage})
        return Array.isArray(result?.result) ? result.result : []
    } catch {
        return []
    }
}

/** The players and links on a Site VODLoft knows for media; others (ads, share buttons) are no media. */
async function knownToVodloft(found: Found[]): Promise<Found[]> {
    const asked = found.filter((media) => media.kind === 'player' || media.kind === 'link')
    if (!asked.length || !can('add_media')) return found.filter((media) => media.kind === 'stream' || media.kind === 'file')
    const {urls} = await apiJson('/sources/media-links', (data) => data as {urls: string[]}, {
        method: 'POST', json: {urls: asked.map((media) => media.url)},
    })
    const known = new Set(urls)
    return found.filter((media) => media.kind === 'stream' || media.kind === 'file' || known.has(media.url))
}

/** The streams the page played and what is in it, once each: a video element's file is also a request the page made,
 *  which knows its size, while the element may have a title. */
function together(streams: Found[], onPage: Found[]): Found[] {
    const merged = streams.map((stream) => {
        const element = onPage.find((media) => media.kind === 'file' && sameMedia(media.url, stream.url))
        return element?.title ? {...stream, title: element.title} : stream
    })
    return [...merged, ...onPage.filter((media) => !streams.some((stream) => sameMedia(stream.url, media.url)))]
}

function hostOf(url: string): string {
    try { return new URL(url).hostname.replace(/^www\./, '') } catch { return url }
}

function Row({media, address, settings}: {media: Found; address: string; settings: QuickDownloadSettingsForUser | undefined}) {
    const [open, setOpen] = useState(false)
    const [options, setOptions] = useState<QuickDownloadOptions | null>(null)
    const [error, setError] = useState<string | null>(null)
    const mayAdd = can('add_media') && (media.kind === 'player' || media.kind === 'link')
    const title = media.title || `${media.label} from ${hostOf(media.url)}`

    const toggle = () => {
        const opening = !open
        setOpen(opening)
        if (opening && !options && !error) {
            fetchQuickDownloadOptions(media.url).then(setOptions, (exc) => setError(messageOf(exc)))
        }
    }
    const add = () => {
        void ext.tabs.create({url: `${address}/add-media?url=${encodeURIComponent(media.url)}`})
        window.close()
    }

    return (
        <li className="extension-found-row">
            <div className="quick-list-row">
                <span className="quick-list-what">
                    <span className="quick-list-title" title={media.url}>{title}</span>
                    <small className="quick-muted">
                        {[media.label, hostOf(media.url), media.sizeBytes ? formatBytes(media.sizeBytes) : null].filter(Boolean).join(' · ')}
                    </small>
                </span>
                <span className="quick-list-actions">
                    {can('quick_downloads') && (
                        <button type="button" className={`btn${open ? ' is-active' : ''}`} aria-expanded={open} onClick={toggle}
                                title="Download the file without adding it to your library">
                            <FontAwesomeIcon icon={faIcon('fass', 'bolt')}/>
                            Quick download
                        </button>
                    )}
                    {mayAdd && (
                        <button type="button" className="btn" onClick={add} title="Open it on Add media in VODLoft">
                            Add
                        </button>
                    )}
                </span>
            </div>
            {open && (error ? <p className="form-error-card" role="alert">{error}</p> : options?.collection ? (
                // A whole collection comes as a ZIP, with a choice of how many of its videos, on VODLoft's own page.
                <p className="quick-muted">
                    This is a whole collection.{' '}
                    <button type="button" className="quick-link-button" onClick={() => {
                        void ext.tabs.create({url: `${address}/quick-download?url=${encodeURIComponent(media.url)}`})
                        window.close()
                    }}>
                        Download it on Quick download in VODLoft
                    </button>
                </p>
            ) : (
                <QuickDownloadForm url={media.url} sourceKey={null} title={title} imageUrl={null} options={options}
                                   settings={settings} waiting={null} onQueued={() => setOpen(false)}/>
            ))}
        </li>
    )
}

/**
 * Everything else on the page, as Video DownloadHelper lists it: the video and audio it plays, the players it embeds,
 * links to media on other sites, and, with "Find media on every page" on, the streams and files it played. Each can be
 * quick downloaded, and what VODLoft knows the Site of can be added.
 */
export default function FoundMedia({address, tabId, pageUrl, settings}: {
    address: string; tabId: number; pageUrl: string; settings: QuickDownloadSettingsForUser | undefined
}) {
    const [found, setFound] = useState<Found[] | null>(null)
    const [everywhere, setEverywhere] = useState(false)
    const [allShown, setAllShown] = useState(false)
    const [problem, setProblem] = useState<string | null>(null)

    useEffect(() => {
        let stale = false
        void findsEverywhere().then((value) => { if (!stale) setEverywhere(value) })
        void Promise.all([streamsOn(tabId), scanned(tabId)])
            .then(([streams, onPage]) => knownToVodloft(together(streams, onPage).filter((media) => media.url !== pageUrl)))
            .then((media) => { if (!stale) setFound(media) }, (exc) => { if (!stale) { setFound([]); setProblem(messageOf(exc)) } })
        return () => { stale = true }
    }, [tabId, pageUrl])

    const changeEverywhere = async (value: boolean) => {
        setProblem(null)
        if (value) {
            // Asked right on the click, before anything is awaited, as browsers require.
            const allowed = await ext.permissions.request(ALL_SITES).catch(() => false)
            if (!allowed) {
                setProblem('The extension can only find media on every page once you allow it to reach every site.')
                return
            }
        }
        setEverywhere(value)
        await setFindsEverywhere(value)
    }

    if (found === null) return null
    const shown = allShown ? found : found.slice(0, FIRST_SHOWN)
    return (
        <section className="quick-list extension-found" aria-labelledby="extension-found">
            <div className="quick-list-heading">
                <h2 id="extension-found">On this page {found.length > 0 && <span className="quick-count">{found.length}</span>}</h2>
            </div>
            {found.length ? (
                <ul>
                    {shown.map((media) => <Row key={media.url} media={media} address={address} settings={settings}/>)}
                </ul>
            ) : (
                <p className="extension-note">
                    {everywhere ? 'No other media found on this page yet. Start the video to find its stream.' : 'No other media found on this page.'}
                </p>
            )}
            {found.length > shown.length && (
                <button type="button" className="quick-link-button" onClick={() => setAllShown(true)}>Show all {found.length}</button>
            )}
            <label className="quick-check extension-auto-save">
                <input type="checkbox" checked={everywhere} onChange={(event) => void changeEverywhere(event.target.checked)}/>
                <span>Find media on every page: the streams and files pages play, also on sites VODLoft has no support for</span>
            </label>
            {problem && <p className="form-error-card" role="alert">{problem}</p>}
        </section>
    )
}
