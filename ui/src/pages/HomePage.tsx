import {useMemo} from 'react'
import {can} from '../lib/access'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {Link} from 'react-router-dom'
import {faIcon} from '../icons/faIcon'

import DownloadProgressStatus from '../components/DownloadProgress/DownloadProgressStatus'
import KeepQuestions from '../components/KeepQuestions/KeepQuestions'
import ApiKeyNote from '../components/ApiKeyNote/ApiKeyNote'
import StorageCard from '../components/StorageCard/StorageCard'
import {
    useLocalMediaProfilesStorage,
    useMediaDownloadsCollection,
    useMovies,
    useRecentlyIndexedEpisodes,
    useCollections,
    useAttention,
} from '../lib/queries'
import {
    DEFAULT_DOWNLOAD_STATUS_FILTER,
    downloadsUrlForStatusFilters,
} from '../lib/downloadStatusFilters'
import {EpisodeIndexedActivityRead} from '../types/schemas/episode'
import {MediaDownloadViewRead} from '../types/schemas/media_download'
import {movieExtraTypeLabel} from '../utils/movieExtras'
import {AttentionAlert, CreatorSuggestionCard, FileAccessCard, alertClass} from '../components/HealthMessages/HealthMessages'
import type {AttentionRead} from '../types/schemas/attention'
import {useDocumentTitle} from '../lib/useDocumentTitle'

const IN_PROGRESS = ['preparing', 'waiting', 'canceling', 'downloading', 'local_processing'] as const
const QUEUED = ['pending'] as const
const PROBLEMS = ['error', 'missing', 'corrupted'] as const
const COMPLETE = ['downloaded', 'redownloaded'] as const
const HOME_SECTION_LIMIT = 3
const RECENT_ACTIVITY_LIMIT = 9

type RecentActivityItem =
    | {kind: 'download'; occurredAt: Date; download: MediaDownloadViewRead}
    | {kind: 'episode-indexed'; occurredAt: Date; episode: EpisodeIndexedActivityRead}

function mediaTitle(download: MediaDownloadViewRead) {
    return download.mediaTitle || download.movieTitle || download.episodeTitle || 'Unknown media'
}

function mediaContext(download: MediaDownloadViewRead) {
    if (download.type === 'movie_extra') {
        return `${movieExtraTypeLabel(download.movieExtraType)} • ${download.movieTitle || 'Movie'}`
    }
    return download.movieTitle ? 'Movie' : download.collectionTitle || 'Episode'
}

/**
 * The Home banner follows the most severe open item. Only a Problem warns: a choice VODLoft waits for still asks for
 * attention, but in blue with a question, as nothing went wrong.
 */
const HEALTH = {
    problem: {className: 'needs-attention', icon: faIcon('fass', 'triangle-exclamation'), title: 'VODLoft needs attention'},
    needs_you: {className: 'waits-for-you', icon: faIcon('fass', 'circle-question'), title: 'VODLoft needs your attention'},
    tip: {className: 'has-suggestions', icon: faIcon('fass', 'circle-info'), title: 'VODLoft is running normally, with tips for you'},
    healthy: {className: 'is-healthy', icon: faIcon('fass', 'circle-check'), title: 'VODLoft is running normally'},
}

/** The banner's line under its title: what needs the user, in a few words. */
function summarize(states: AttentionRead[]) {
    const count = (kind: string) => states.filter((state) => state.kind === kind).length
    const failed = count('download_failed')
    const keep = count('keep_question')
    const tips = states.filter((state) => state.severity === 'tip').length
    return [
        failed ? `${failed} download problem${failed === 1 ? '' : 's'}` : null,
        ...states
            .filter((state) => state.severity !== 'tip' && state.kind !== 'download_failed' && state.kind !== 'keep_question')
            .map((state) => state.title),
        keep ? `${keep} download${keep === 1 ? '' : 's'} removed from ${keep === 1 ? 'its Site' : 'their Site'}` : null,
        tips ? `${tips} tip${tips === 1 ? '' : 's'}` : null,
    ].filter(Boolean).join(' • ')
}

export default function HomePage() {
    useDocumentTitle('Home')
    const {data: collections} = useCollections()
    const {data: movies} = useMovies()
    const {data: storage} = useLocalMediaProfilesStorage()
    const defaultDownloadStatuses = useMemo(
        () => [...DEFAULT_DOWNLOAD_STATUS_FILTER].sort(),
        [],
    )
    const downloadsQuery = useMediaDownloadsCollection({
        statuses: defaultDownloadStatuses,
        order: 'workflow',
        initialCount: HOME_SECTION_LIMIT,
        batchSize: 50,
    })
    const problemsQuery = useMediaDownloadsCollection({
        statuses: PROBLEMS,
        order: 'workflow',
        initialCount: HOME_SECTION_LIMIT,
        batchSize: HOME_SECTION_LIMIT,
    })
    const recentDownloadsQuery = useMediaDownloadsCollection({
        statuses: COMPLETE,
        order: 'recent',
        initialCount: RECENT_ACTIVITY_LIMIT,
        batchSize: RECENT_ACTIVITY_LIMIT,
    })
    const {data: indexedEpisodes} = useRecentlyIndexedEpisodes(RECENT_ACTIVITY_LIMIT)
    const active = downloadsQuery.data
        .filter((download) => (
            IN_PROGRESS.includes(download.downloadStatus as typeof IN_PROGRESS[number])
            || QUEUED.includes(download.downloadStatus as typeof QUEUED[number])
        ))
        .slice(0, HOME_SECTION_LIMIT)
    // Everything that needs the user: what VODLoft keeps open until it is fixed or answered, problems first.
    const attentionQuery = useAttention()
    const states = attentionQuery.data ?? []
    const ofKind = (kind: string) => states.filter((state) => state.kind === kind)
    const keepQuestions = ofKind('keep_question')
    const failedDownloads = ofKind('download_failed')
    const health = HEALTH[
        states.some((state) => state.severity === 'problem') ? 'problem'
            : states.some((state) => state.severity === 'needs_you') ? 'needs_you'
                : states.some((state) => state.severity === 'tip') ? 'tip' : 'healthy'
    ]
    const hasAttention = states.length > 0
    const downloadError = (
        downloadsQuery.error
        ?? problemsQuery.error
        ?? recentDownloadsQuery.error
    )
    const activeSectionIsEmpty = active.length === 0
    const attentionSectionIsEmpty = attentionQuery.isSuccess && !hasAttention
    const attentionSummary = summarize(states)
    const recentActivity = useMemo(() => {
        const activity: RecentActivityItem[] = []

        for (const download of recentDownloadsQuery.data) {
            const occurredAt = download.finishedAt ?? download.downloadedAt
            if (!occurredAt) continue
            activity.push({kind: 'download', occurredAt, download})
        }

        for (const episode of indexedEpisodes ?? []) {
            activity.push({
                kind: 'episode-indexed',
                occurredAt: episode.indexedAt,
                episode,
            })
        }

        return activity
            .sort((left, right) => right.occurredAt.getTime() - left.occurredAt.getTime())
            .slice(0, RECENT_ACTIVITY_LIMIT)
    }, [indexedEpisodes, recentDownloadsQuery.data])

    const downloadHref = (download: MediaDownloadViewRead) => {
        if (download.movieSlug) return `/movie/${download.movieSlug}`
        if (download.collectionSlug && download.episodeSlug) return `/collection/${download.collectionSlug}/episode/${download.episodeSlug}`
        return '/downloads'
    }

    return (
        <section className="view operations-home" aria-labelledby="home-title">
            <div className="view-header">
                <div>
                    <h1 id="home-title">Home</h1>
                    <p className="view-description">What VODLoft is doing now and anything that needs your attention.</p>
                </div>
                {can('add_media') && (
                    <Link className="btn btn-primary" to="/add">
                        <FontAwesomeIcon icon={faIcon('fass', 'plus')}/> Add media
                    </Link>
                )}
            </div>

            <div className={`system-health ${health.className}`}>
                <FontAwesomeIcon icon={health.icon}/>
                <div>
                    <strong>{health.title}</strong>
                    <small>
                        {hasAttention ? attentionSummary
                            : attentionQuery.isPending ? 'Checking what needs your attention…'
                                : 'No download, metadata, profile or Site problems detected'}
                    </small>
                </div>
            </div>

            <ApiKeyNote/>

            <div className="operation-stats" aria-label="VODLoft status summary">
                <Link to={downloadsUrlForStatusFilters('downloading', 'local_processing')}><span>Active</span><strong>{IN_PROGRESS.reduce((total, status) => total + (downloadsQuery.facets[status] ?? 0), 0)}</strong></Link>
                <Link to={downloadsUrlForStatusFilters('pending')}><span>Queued</span><strong>{downloadsQuery.facets.pending ?? 0}</strong></Link>
                <Link to={downloadsUrlForStatusFilters('error', 'missing', 'corrupted')}><span>Failed</span><strong>{problemsQuery.total}</strong></Link>
                <Link to="/library"><span>Library</span><strong>{(collections?.length || 0) + (movies?.length || 0)}</strong></Link>
                {can('local_media_profiles') && (
                    <StorageCard storage={storage}/>
                )}
            </div>

            {downloadError && <div className="form-error-card" role="alert">Could not load download status: {downloadError.message}</div>}

            <div className="operations-grid">
                <section
                    className={`operation-section${activeSectionIsEmpty ? ' mobile-empty-section' : ''}`}
                    aria-labelledby="active-downloads-title"
                >
                    <div className="operation-section-header"><h2 id="active-downloads-title">Downloading now</h2><Link to="/downloads">All downloads</Link></div>
                    {active.length ? active.map((download) => (
                        <Link className="operation-download" key={download.id} to={downloadHref(download)}>
                            <span className="operation-icon"><FontAwesomeIcon icon={faIcon('fass', download.movieSlug ? 'clapperboard' : 'podcast')}/></span>
                            <span className="operation-download-copy"><strong>{mediaTitle(download)}</strong><small>{mediaContext(download)} • {download.localMediaProfileName}</small><DownloadProgressStatus presentation={download.presentation} compact details={false}/></span>
                        </Link>
                    )) : <div className="operation-empty"><FontAwesomeIcon icon={faIcon('fass', 'check')}/><span>No active downloads</span></div>}
                </section>

                <section
                    className={`operation-section${attentionSectionIsEmpty ? ' mobile-empty-section' : ''}`}
                    aria-labelledby="attention-title"
                >
                    <div className="operation-section-header"><h2 id="attention-title">Needs attention</h2></div>
                    {attentionQuery.isError && (
                        <div className={alertClass('error')} role="alert">
                            <FontAwesomeIcon icon={faIcon('fass', 'triangle-exclamation')}/>
                            <span><strong>Needs attention</strong><small>VODLoft could not read what needs you: {attentionQuery.error.message}</small></span>
                        </div>
                    )}
                    {states.map((state) => {
                        switch (state.kind) {
                            case 'keep_question':
                                // One card asks about every download that left its Source, where the first one is.
                                return state === keepQuestions[0]
                                    ? <KeepQuestions key="keep-questions" questions={keepQuestions}/> : null
                            case 'download_failed': {
                                const index = failedDownloads.indexOf(state)
                                if (index < HOME_SECTION_LIMIT) return <AttentionAlert key={state.id} state={state}/>
                                if (index > HOME_SECTION_LIMIT) return null
                                return (
                                    <Link className="operation-alert-more" key="failed-more" to={downloadsUrlForStatusFilters(...PROBLEMS)}>
                                        {`${failedDownloads.length - HOME_SECTION_LIMIT} more failed downloads`}
                                    </Link>
                                )
                            }
                            case 'creators_to_group':
                                return <CreatorSuggestionCard key={state.id} state={state}/>
                            case 'downloads_not_ours':
                            case 'adopted_not_ours':
                            case 'files_to_delete':
                                return <FileAccessCard key={state.id} state={state}/>
                            default:
                                return <AttentionAlert key={state.id} state={state}/>
                        }
                    })}
                    {attentionQuery.isSuccess && !hasAttention && <div className="operation-empty"><FontAwesomeIcon icon={faIcon('fass', 'circle-check')}/><span>Nothing needs attention</span></div>}
                </section>
            </div>

            <section className="operation-section recent-activity" aria-labelledby="recent-title">
                <div className="operation-section-header"><h2 id="recent-title">Recent activity</h2></div>
                {recentActivity.length ? recentActivity.map((activity) => {
                    if (activity.kind === 'download') {
                        const {download} = activity
                        return (
                            <Link className="recent-download" key={`download-${download.id}`} to={downloadHref(download)}>
                                <FontAwesomeIcon icon={faIcon('fass', 'circle-check')}/><span><strong>{mediaTitle(download)}</strong><small>{mediaContext(download)} • {download.localMediaProfileName}</small></span><time>{activity.occurredAt.toLocaleString()}</time>
                            </Link>
                        )
                    }

                    const {episode} = activity
                    return (
                        <Link
                            className="recent-download recent-indexed-episode"
                            key={`episode-indexed-${episode.id}`}
                            to={`/collection/${episode.collectionSlug}/episode/${episode.slug}`}
                        >
                            <FontAwesomeIcon icon={faIcon('fass', 'circle-plus')}/><span><strong>{episode.title}</strong><small>{episode.collectionTitle} • Indexed</small></span><time>{activity.occurredAt.toLocaleString()}</time>
                        </Link>
                    )
                }) : <div className="operation-empty"><span>No recent activity yet</span></div>}
            </section>
        </section>
    )
}
