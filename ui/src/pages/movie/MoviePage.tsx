import {useEffect, useMemo, useRef, useState} from 'react'
import FilesStayNote from '../../components/common/FilesStayNote'
import {useFileChangeRules} from '../../lib/fileChanges'
import type {TaskOperationRead} from '../../types/schemas/operation'
import {operationControls as sharedOperationControls} from '../../lib/operationControls'
import {addedByLabel, can} from '../../lib/access'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {Link, useNavigate, useParams} from 'react-router-dom'
import {useQueryClient} from '@tanstack/react-query'
import toast from '../../lib/toast'
import {faIcon} from '../../icons/faIcon'
import SiteLink from '../../components/common/SiteLink'

import ActionConfirmDialogue from '../../components/ActionConfirmDialogue/ActionConfirmDialogue'
import RedownloadSwitch from '../../components/ActionConfirmDialogue/RedownloadSwitch'
import ActionMenu, {type ActionMenuItem} from '../../components/ActionMenu/ActionMenu'
import RunningActions from '../../components/RunningActions/RunningActions'
import DownloadProgressStatus from '../../components/DownloadProgress/DownloadProgressStatus'
import DownloadProgressButton from '../../components/DownloadProgress/DownloadProgressButton'
import ConfirmDialog from '../../components/ConfirmDialog/ConfirmDialog'
import DownloadLogDialog from '../../components/MediaDownload/DownloadLogDialog'
import {toImageUrl} from '../../components/Episode/EpisodeCard'
import {useActiveOperation} from '../../components/OperationNotifier/OperationNotifier'
import {frontendOperationDefinitions} from '../../lib/operationDefinitions'
import {useDailywireMovie, useLocalMediaProfiles, useMovieDownloads, useMovies, useSourceLookup} from '../../lib/queries'
import SourceBadge from '../../components/Source/SourceBadge'
import {DrmBadge, DrmNotice} from '../../components/common/DrmProtected'
import {DAILYWIRE_SOURCE_KEY} from '../../types/schemas/source'
import {sourceControls} from '../../lib/sourceControls'
import {
    OperationControlError,
    type OperationControlAction,
    OperationStartError,
    useControlOperation,
    useStartOperation,
    useStartingOperations,
} from '../../lib/operations'
import {MovieExtraType} from '../../types/schemas/dailywire_catalog'
import {MediaDownloadViewRead} from '../../types/schemas/media_download'
import {MovieRead, MovieReadSchema} from '../../types/schemas/movie'
import {getErrorMessageFromResponse} from '../../utils/helpers'
import {movieExtraTypeLabel} from '../../utils/movieExtras'
import SimpleSelect from '../../components/common/SimpleSelect'
import {createSelectRegistry} from '../../utils/selectRegistry'
import {isLocalMediaProfileAvailableForSite, videoProfileKeeps} from '../../types/local_media_profile'
import './MoviePage.css'
import {apiUrl} from '../../lib/api'
import {type DownloadStarts, startLabel, useDownloadStarts} from '../../lib/downloadStarts'
import {refreshFrontendPuller} from '../../lib/puller'
import {addLocalMediaProfilePath} from '../../types/local_media_profile'
import LinkedText from '../../components/common/LinkedText'
import {useDocumentTitle} from '../../lib/useDocumentTitle'

type MovieExtraSummary = {
    id?: number
    slug: string
    title: string
    movieExtraType: MovieExtraType
    duration: number
    sharingUrl?: string | null
    thumbnailLandscapePath?: string | null
    backgroundImagePath?: string | null
}

type MovieDownloadControlProps = {
    download?: MediaDownloadViewRead
    label: string
    downloadedLabel?: string
    progressLabel: string
    queueing: boolean
    disabled: boolean
    primary?: boolean
    panel?: boolean
    controlBusy: boolean
    starts: DownloadStarts
    onStart: () => void
    onOpenLog: (downloadId: number) => void
    onRetry: (download: MediaDownloadViewRead) => void
    onCancel: (download: MediaDownloadViewRead) => void
}

function MovieDownloadControl({download, label, downloadedLabel, progressLabel, queueing, disabled, primary = true,
    panel = false, controlBusy, starts, onStart, onOpenLog, onRetry, onCancel}: MovieDownloadControlProps) {
    // While a re-download is on its way, the button already shows it starting and can cancel it.
    const starting = starts.isStarting(download)
    return <div className={`movie-media-download-control${panel ? ' is-panel' : ''}`}>
        <DownloadProgressButton download={download && starts.present(download)} label={label} downloadedLabel={downloadedLabel}
            ariaLabel={progressLabel} starting={queueing}
            onStart={onStart} onRetry={download ? () => onRetry(download) : undefined}
            onCancel={download ? () => onCancel(download) : undefined}
            disabled={disabled} controlBusy={controlBusy && !starting} primary={primary}/>
        {download && <button type="button" className="icon-btn movie-download-log-button" onClick={() => onOpenLog(download.id)}
                             title="View download log" aria-label={`View download log for ${progressLabel}`}>
            <FontAwesomeIcon icon={faIcon('fass', 'file-lines')}/>
        </button>}
    </div>
}

function formatDuration(seconds: number) {
    if (!seconds) return null
    const hours = Math.floor(seconds / 3600)
    const minutes = Math.round((seconds % 3600) / 60)
    return hours ? `${hours}h ${minutes}m` : `${minutes}m`
}

function formatReleaseDate(value?: string | null) {
    if (!value) return null
    const parsed = new Date(`${value}T00:00:00Z`)
    if (Number.isNaN(parsed.getTime())) return value
    return parsed.toLocaleDateString(undefined, {
        year: 'numeric',
        month: 'long',
        day: 'numeric',
        timeZone: 'UTC',
    })
}

export default function MoviePage() {
    const {slug} = useParams()
    const navigate = useNavigate()
    const queryClient = useQueryClient()
    const startOperation = useStartOperation()
    const controlOperation = useControlOperation()
    const {isStarting, onStartingChange} = useStartingOperations()
    const {data: localMovies, error: localMoviesError} = useMovies()
    const localMovie = useMemo(
        () => localMovies?.find((item) => item.slug === slug),
        [localMovies, slug],
    )
    const {
        data: dailywireMovie,
        error: dailywireMovieError,
    } = useDailywireMovie(localMovies && !localMovie ? slug : undefined)
    const movie = localMovie ?? dailywireMovie
    useDocumentTitle(movie?.title)
    // A movie that is not in the library yet is previewed from The Daily Wire, the only Source with movies so far.
    const sourceKey = localMovie?.sourceKey ?? DAILYWIRE_SOURCE_KEY
    const sources = useSourceLookup()
    const sourceName = sources.name(sourceKey)
    const collectionsExtras = sourceControls(localMovie).movieExtras
    const drmProtected = Boolean(localMovie?.drmProtected)
    const refreshAttemptedSlugs = useRef(new Set<string>())
    const shouldRefreshMovie = Boolean(
        localMovie && (localMovie.status !== 'published' || !localMovie.hasVideo),
    )
    const {data: profiles} = useLocalMediaProfiles()
    const {data: downloads} = useMovieDownloads(slug)
    const refreshExtrasOperation = useActiveOperation(
        'movie.refresh_extras',
        'movie',
        localMovie?.id ?? null,
    )
    const redownloadOperation = useActiveOperation(
        'movie.redownload_media',
        'movie',
        localMovie?.id ?? null,
    )
    const deleteDownloadsOperation = useActiveOperation(
        'movie.delete_downloads',
        'movie',
        localMovie?.id ?? null,
    )
    const videoProfiles = useMemo(
        // A profile limited to other Sites still shows the download it already made. A movie that is not in the
        // library yet comes from The Daily Wire, whose Site has its Source's key.
        () => profiles?.filter((profile) => profile.type === 'video' && videoProfileKeeps(profile, 'movies') && (
            isLocalMediaProfileAvailableForSite(profile, localMovie?.site?.key ?? DAILYWIRE_SOURCE_KEY)
            || !!downloads?.some((download) => download.localMediaProfileId === profile.id)
        )) || [],
        [profiles, localMovie?.site?.key, downloads],
    )
    const videoProfileReg = useMemo(() => {
        const spec: Record<string, {label: string}> = {}
        const values: string[] = []
        for (const profile of videoProfiles) {
            const value = String(profile.id)
            spec[value] = {label: profile.name}
            values.push(value)
        }
        return createSelectRegistry('MovieVideoLocalMediaProfile', spec, values)
    }, [videoProfiles])
    const [profileId, setProfileId] = useState('')
    const [submitting, setSubmitting] = useState<string | null>(null)
    const [addingMovie, setAddingMovie] = useState(false)
    const [confirmDelete, setConfirmDelete] = useState(false)
    const [deleteDownloadsConfirm, setDeleteDownloadsConfirm] = useState(false)
    const [redownloadAfterDelete, setRedownloadAfterDelete] = useState(false)
    const deletesFiles = useFileChangeRules().deletes
    const [deleting, setDeleting] = useState(false)
    const [retryingMetadata, setRetryingMetadata] = useState(false)
    const [refreshingExtrasStarting, setRefreshingExtrasStarting] = useState(false)
    const [logDownloadId, setLogDownloadId] = useState<number | null>(null)
    const [downloadControlBusy, setDownloadControlBusy] = useState<string | null>(null)
    const downloadStarts = useDownloadStarts()
    const [operationControlBusy, setOperationControlBusy] = useState<string | null>(null)
    const refreshingExtras = refreshingExtrasStarting || refreshExtrasOperation !== undefined

    const selectedProfileDownloads = useMemo(() => {
        const selectedProfileId = Number(profileId)
        if (!selectedProfileId) return []
        return (downloads ?? []).filter((download) => download.localMediaProfileId === selectedProfileId)
    }, [downloads, profileId])
    const movieDownload = useMemo(
        () => selectedProfileDownloads.find((download) => download.type === 'movie'),
        [selectedProfileDownloads],
    )
    const extraDownloadsBySlug = useMemo(() => {
        const result = new Map<string, MediaDownloadViewRead>()
        for (const download of selectedProfileDownloads) {
            if (download.type === 'movie_extra' && download.mediaSlug) {
                result.set(download.mediaSlug, download)
            }
        }
        return result
    }, [selectedProfileDownloads])
    const logDownload = useMemo(
        () => downloads?.find((download) => download.id === logDownloadId) ?? null,
        [downloads, logDownloadId],
    )

    useEffect(() => {
        if (!profileId && videoProfiles[0]) setProfileId(String(videoProfiles[0].id))
    }, [profileId, videoProfiles])

    useEffect(() => {
        if (
            !slug
            || !shouldRefreshMovie
            || refreshAttemptedSlugs.current.has(slug)
        ) return

        refreshAttemptedSlugs.current.add(slug)
        const controller = new AbortController()
        const refresh = async () => {
            try {
                const response = await fetch(
                    `${apiUrl()}/movies/${encodeURIComponent(slug)}/refresh`,
                    {
                        method: 'POST',
                        credentials: 'include',
                        signal: controller.signal,
                    },
                )
                if (response.ok) {
                    const refreshedMovie = MovieReadSchema.parse(await response.json())
                    queryClient.setQueryData<MovieRead[]>(['movies'], (movies) =>
                        movies?.map((item) => item.slug === refreshedMovie.slug ? refreshedMovie : item),
                    )
                }
            } catch {
                // The persisted movie remains fully usable when Daily Wire is unavailable.
            }
        }
        void refresh()
        return () => controller.abort()
    }, [queryClient, shouldRefreshMovie, slug])

    const startMovieDownload = async () => {
        if (!slug || !profileId || !movie) return
        await startDownloadRequest({
            key: 'movie',
            path: `/movies/${encodeURIComponent(slug)}/downloads`,
            label: 'Movie',
            successMessage: `Started downloading movie: ${movie.title}`,
        })
    }

    const startExtraDownload = async (extra: MovieExtraSummary) => {
        if (!slug || !profileId) return
        await startDownloadRequest({
            key: `extra:${extra.slug}`,
            path: `/movies/${encodeURIComponent(slug)}/extras/${encodeURIComponent(extra.slug)}/downloads`,
            label: movieExtraTypeLabel(extra.movieExtraType),
            successMessage: `Started downloading movie extra: ${extra.title}`,
        })
    }

    const startDownloadRequest = async ({key, path, label, successMessage}: {key: string; path: string; label: string; successMessage: string}) => {
        if (!movie) return
        const movieWasAlreadyIndexed = Boolean(localMovie)
        setSubmitting(key)
        try {
            const response = await fetch(`${apiUrl()}${path}`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                credentials: 'include',
                body: JSON.stringify({localMediaProfileId: Number(profileId)}),
            })
            if (!response.ok) {
                const {error: message} = await getErrorMessageFromResponse(response)
                await queryClient.invalidateQueries({queryKey: ['movies']})
                toast.error(message || `Could not start the ${label.toLocaleLowerCase()} download`)
                return
            }
            if (!movieWasAlreadyIndexed) toast.success(`${movie.title} added to VODLoft`)
            toast.success(successMessage)
            await Promise.all([
                queryClient.invalidateQueries({queryKey: ['movies']}),
                queryClient.invalidateQueries({queryKey: ['movieDownloads', slug]}),
                queryClient.invalidateQueries({queryKey: ['mediaDownloads']}),
                queryClient.invalidateQueries({queryKey: ['mediaDownloadsView']}),
            ])
        } catch {
            toast.error(`Could not start the ${label.toLocaleLowerCase()} download`)
        } finally {
            setSubmitting(null)
        }
    }

    const sendDownloadControl = async (download: MediaDownloadViewRead, action: 'retry' | 'cancel'): Promise<boolean> => {
        const busyKey = `${download.id}:${action}`
        setDownloadControlBusy(busyKey)
        let accepted = false
        try {
            const base = apiUrl()
            const response = await fetch(`${base}/media-downloads/${download.id}/${action}`, {
                method: 'POST',
                credentials: 'include',
            })
            if (!response.ok) {
                const {error: message} = await getErrorMessageFromResponse(response)
                toast.error(message || `Could not ${action} the download`)
                return false
            }
            accepted = true
            const retryLabel = download.artifactStatus === 'available' ? 'Re-download queued' : 'Download queued for retry'
            toast.success(action === 'retry' ? retryLabel : 'Download canceled')
        } catch {
            toast.error(`Could not ${action} the download`)
        } finally {
            await Promise.all([
                queryClient.invalidateQueries({queryKey: ['movieDownloads', slug]}),
                queryClient.invalidateQueries({queryKey: ['mediaDownloads']}),
                queryClient.invalidateQueries({queryKey: ['mediaDownloadsView']}),
                refreshFrontendPuller(queryClient),
            ])
            setDownloadControlBusy((current) => current === busyKey ? null : current)
        }
        return accepted
    }

    const controlDownload = async (download: MediaDownloadViewRead, action: 'retry' | 'cancel') => {
        if (action === 'cancel') {
            await downloadStarts.cancel(download, () => sendDownloadControl(download, 'cancel'))
            return
        }
        if (downloadControlBusy !== null) return
        await downloadStarts.start(
            download,
            startLabel(download),
            () => sendDownloadControl(download, 'retry'),
            () => sendDownloadControl(download, 'cancel'),
        )
    }

    const addMovie = async () => {
        if (!slug || !movie || addingMovie) return
        setAddingMovie(true)
        try {
            const response = await fetch(
                `${apiUrl()}/movies/${encodeURIComponent(slug)}/index`,
                {method: 'POST', credentials: 'include'},
            )
            if (!response.ok) {
                const {error: message} = await getErrorMessageFromResponse(response)
                toast.error(message || `Could not add ${movie.title} to VODLoft`)
                return
            }
            toast.success(`${movie.title} added to VODLoft`)
            await queryClient.invalidateQueries({queryKey: ['movies']})
            navigate(`/movie/${encodeURIComponent(slug)}`, {replace: true})
        } catch {
            toast.error(`Could not add ${movie.title} to VODLoft`)
        } finally {
            setAddingMovie(false)
        }
    }

    const refreshMovieExtras = async () => {
        if (!slug || !localMovie || refreshingExtras) return
        setRefreshingExtrasStarting(true)
        try {
            const base = apiUrl()
            await startOperation(
                `${base}/movies/${encodeURIComponent(slug)}/extras/refresh`,
                {method: 'POST'},
            )
            toast.success('Movie-extra refresh started')
        } catch (error) {
            const detail = error instanceof OperationStartError ? error.message : undefined
            toast.error(detail ? `Could not refresh movie extras: ${detail}` : 'Could not refresh movie extras')
        } finally {
            setRefreshingExtrasStarting(false)
        }
    }

    const retryReleaseMetadata = async () => {
        if (!slug || !localMovie || retryingMetadata) return
        setRetryingMetadata(true)
        try {
            const response = await fetch(
                `${apiUrl()}/movies/${encodeURIComponent(slug)}/release-metadata/retry`,
                {method: 'POST', credentials: 'include'},
            )
            if (!response.ok) {
                const {error: message} = await getErrorMessageFromResponse(response)
                toast.error(message || 'Could not retry the TMDB lookup')
                return
            }

            const result = await response.json()
            await queryClient.invalidateQueries({queryKey: ['movies']})
            if (result.releaseDateLookupStatus === 'matched') {
                toast.success('Movie release date found')
            } else if (result.releaseDateLookupStatus === 'error') {
                toast.error(result.releaseDateLookupError || 'TMDB lookup failed again')
            } else if (result.releaseDateLookupStatus === 'ambiguous') {
                toast.error('TMDB found multiple possible matches and could not choose one safely')
            } else {
                toast.error('TMDB could not find a confident match for this movie')
            }
        } catch {
            toast.error('Could not retry the TMDB lookup')
        } finally {
            setRetryingMetadata(false)
        }
    }

    const controlTaskOperation = async (
        operationId: string,
        action: OperationControlAction,
        label: string,
    ) => {
        if (operationControlBusy !== null) return
        const busyKey = `${operationId}:${action}`
        setOperationControlBusy(busyKey)
        try {
            await controlOperation(operationId, action)
            toast.success(action === 'restart' ? `${label} restarted` : `${label} canceled`)
        } catch (controlError) {
            const detail = controlError instanceof OperationControlError ? controlError.message : undefined
            toast.error(`Could not ${action} ${label}${detail ? `: ${detail}` : ''}`)
        } finally {
            setOperationControlBusy((current) => current === busyKey ? null : current)
        }
    }

    const operationControls = (operation: TaskOperationRead | undefined, label: string, restartable = true) => (
        sharedOperationControls(operation, label, {
            restartable, busy: operationControlBusy !== null,
            onControl: (operationId, action) => void controlTaskOperation(operationId, action, label),
        })
    )

    const deleteMovie = async () => {
        if (!slug || !localMovie || deleting) return
        setDeleting(true)
        try {
            const response = await fetch(
                `${apiUrl()}/movies/${encodeURIComponent(slug)}`,
                {method: 'DELETE', credentials: 'include'},
            )
            if (!response.ok) {
                const {error: message} = await getErrorMessageFromResponse(response)
                toast.error(message || 'Could not delete the movie')
                return
            }
            setConfirmDelete(false)
            await Promise.all([
                queryClient.invalidateQueries({queryKey: ['movies']}),
                queryClient.invalidateQueries({queryKey: ['movieDownloads', slug]}),
                queryClient.invalidateQueries({queryKey: ['mediaDownloads']}),
                queryClient.invalidateQueries({queryKey: ['mediaDownloadsView']}),
            ])
            navigate('/library?type=movies')
        } catch {
            toast.error('Could not delete the movie')
        } finally {
            setDeleting(false)
        }
    }

    const movieError = localMoviesError ?? dailywireMovieError
    if (!movie && !movieError) return <section className="view"><p>Loading movie…</p></section>
    if (movieError || !movie) return <section className="view"><div className="form-error-card" role="alert">Could not load this movie: {movieError?.message || 'Movie not found'}</div></section>

    const isUpcoming = localMovie ? localMovie.status === 'scheduled' : dailywireMovie?.isUpcoming ?? false
    const hero = toImageUrl(movie.backgroundImagePath || movie.thumbnailLandscapePath || movie.thumbnailPortraitPath)
    const duration = formatDuration(movie.duration)
    const featuredTrailer: MovieExtraSummary | null = localMovie?.officialTrailer ?? dailywireMovie?.trailer ?? null
    const movieExtras: MovieExtraSummary[] = localMovie?.movieExtras ?? dailywireMovie?.movieExtras ?? []
    const expectedReleaseDate = formatReleaseDate(
        localMovie ? (isUpcoming ? localMovie.releaseDate : null) : dailywireMovie?.expectedReleaseDate,
    )
    const featuredTrailerDownload = featuredTrailer
        ? extraDownloadsBySlug.get(featuredTrailer.slug)
        : undefined
    const controlBusy = downloadControlBusy !== null
    const hasDownloadedMedia = (downloads ?? []).some((download) => download.artifactStatus !== 'absent')
    const deleteDownloadsBusy = deleteDownloadsOperation !== undefined || redownloadOperation !== undefined

    const actionItems: ActionMenuItem[] = [
        ...(collectionsExtras ? [{
            label: 'Refresh extras',
            icon: faIcon('fass', 'rotate'),
            disabled: refreshingExtras,
            disabledReason: refreshExtrasOperation
                ? 'A movie-extra refresh is running.'
                : refreshingExtrasStarting
                    ? 'This task is starting...'
                    : undefined,
            operation: refreshExtrasOperation,
            starting: refreshingExtrasStarting,
            controls: operationControls(refreshExtrasOperation, 'movie-extra refresh'),
            onSelect: () => void refreshMovieExtras(),
        }] : []),
        {
            label: 'Delete downloads',
            icon: faIcon('fass', 'trash'),
            tone: 'danger',
            separatorBefore: true,
            disabled: deleteDownloadsBusy || !hasDownloadedMedia,
            disabledReason: deleteDownloadsOperation
                ? 'A delete downloads operation is running for this movie.'
                : redownloadOperation
                    ? 'A re-download operation is running for this movie.'
                    : !hasDownloadedMedia
                        ? 'This movie has no downloaded media.'
                        : undefined,
            operation: deleteDownloadsOperation ?? redownloadOperation,
            starting: isStarting('movie.delete_downloads') || isStarting('movie.redownload_media'),
            controls: deleteDownloadsOperation
                ? operationControls(deleteDownloadsOperation, 'delete downloads')
                : operationControls(redownloadOperation, 're-download', false),
            onSelect: () => {
                setRedownloadAfterDelete(false)
                setDeleteDownloadsConfirm(true)
            },
        },
    ]

    return (
        <section className="view movie-detail-view" aria-labelledby="movie-title">
            <div className="movie-hero" style={hero ? {backgroundImage: `linear-gradient(0deg, var(--bg) 0%, rgba(9,18,33,.15) 72%), url(${hero})`} : undefined}>
                <div>
                    <div className="movie-kicker-row">
                        <span className="movie-kicker"><FontAwesomeIcon icon={faIcon('fass', 'clapperboard')}/> Movie</span>
                        {isUpcoming && <span className="movie-upcoming-badge">Upcoming</span>}
                        <SourceBadge sourceKey={sourceKey}/>
                        {drmProtected && <DrmBadge/>}
                    </div>
                    <h1 id="movie-title">{movie.title}</h1>
                    <p>{[movie.authorName, duration, movie.matureRating, addedByLabel(localMovie?.addedBy)].filter(Boolean).join(' • ')}</p>
                    {isUpcoming && expectedReleaseDate && (
                        <p className="movie-expected-release">Expected release {expectedReleaseDate}</p>
                    )}
                </div>
            </div>

            <div className="movie-detail-actions">
                {featuredTrailer?.sharingUrl && (
                    <a className="btn btn-secondary" href={featuredTrailer.sharingUrl} target="_blank" rel="noreferrer">
                        <FontAwesomeIcon icon={faIcon('fass', 'play')}/> Watch trailer
                    </a>
                )}
                {movie.sharingUrl && (
                    <SiteLink url={movie.sharingUrl} siteName={localMovie?.site?.name ?? sourceName} site={localMovie?.site}/>
                )}
                {localMovies && !localMovie && can('library', 'manage') && (
                    <button type="button" className="btn btn-primary" onClick={() => void addMovie()} disabled={addingMovie || submitting !== null}>
                        <FontAwesomeIcon icon={faIcon('fass', 'plus')}/>
                        {addingMovie ? 'Adding to VODLoft…' : 'Add to VODLoft'}
                    </button>
                )}
                {localMovie && slug && can('library', 'manage') && (
                    <Link className="btn" to={`/edit-movie/${encodeURIComponent(slug)}`}>
                        <FontAwesomeIcon icon={faIcon('fass', 'pen-to-square')} />
                        <span>Edit</span>
                    </Link>
                )}
                {localMovie?.releaseDateLookupStatus === 'error' && (
                    <button type="button" className="btn" onClick={() => void retryReleaseMetadata()} disabled={retryingMetadata}>
                        <FontAwesomeIcon icon={faIcon('fass', 'rotate')}/>
                        {retryingMetadata ? 'Retrying TMDB…' : 'Retry TMDB lookup'}
                    </button>
                )}
                {localMovie && (
                    <button type="button" className="btn btn-danger" onClick={() => setConfirmDelete(true)}>
                        <FontAwesomeIcon icon={faIcon('fass', 'trash')}/> Delete
                    </button>
                )}
                {localMovie && (
                    <ActionMenu items={actionItems}/>
                )}
            </div>

            {localMovie && <RunningActions className="movie-running-actions" actions={actionItems}/>}

            <div className="movie-detail-layout">
                <div className="movie-description">
                    <h2>About this movie</h2>
                    <p>{movie.description ? <LinkedText text={movie.description}/> : `${sourceName} did not provide a description for this movie.`}</p>
                </div>

                <aside className="movie-download-panel" aria-labelledby="download-movie-title">
                    <h2 id="download-movie-title">Download movie media</h2>
                    <p>
                        {isUpcoming
                            ? 'The full movie is not available yet. Published extras can be downloaded now.'
                            : 'A movie and its extras use the same Video Local Media Profile.'}
                    </p>
                    {videoProfiles.length ? (
                        <>
                            <label htmlFor="movie-profile">Local Media Profile</label>
                            <SimpleSelect
                                inputId="movie-profile"
                                registry={videoProfileReg}
                                value={profileId}
                                onChange={setProfileId}
                            />
                            {drmProtected ? (
                                <DrmNotice/>
                            ) : movie.hasVideo && !isUpcoming ? (
                                <MovieDownloadControl
                                    download={movieDownload}
                                    label="Download movie"
                                    downloadedLabel="Movie downloaded"
                                    progressLabel={movie.title}
                                    queueing={submitting === 'movie'}
                                    disabled={submitting !== null || addingMovie || !profileId}
                                    panel
                                    controlBusy={controlBusy}
                                    starts={downloadStarts}
                                    onStart={() => void startMovieDownload()}
                                    onOpenLog={setLogDownloadId}
                                    onRetry={(download) => void controlDownload(download, 'retry')}
                                    onCancel={(download) => void controlDownload(download, 'cancel')}
                                />
                            ) : (
                                <div className="movie-download-unavailable" role="status">
                                    {isUpcoming
                                        ? expectedReleaseDate
                                            ? `Full movie expected ${expectedReleaseDate}.`
                                            : 'Full movie has not been released yet.'
                                        : `${sourceName} has no video for the full movie yet.`}
                                </div>
                            )}
                            {featuredTrailer && (
                                <MovieDownloadControl
                                    download={featuredTrailerDownload}
                                    label="Download trailer"
                                    downloadedLabel="Trailer downloaded"
                                    progressLabel={featuredTrailer.title}
                                    queueing={submitting === `extra:${featuredTrailer.slug}`}
                                    disabled={submitting !== null || addingMovie || !profileId}
                                    primary={false}
                                    panel
                                    controlBusy={controlBusy}
                                    starts={downloadStarts}
                                    onStart={() => void startExtraDownload(featuredTrailer)}
                                    onOpenLog={setLogDownloadId}
                                    onRetry={(download) => void controlDownload(download, 'retry')}
                                    onCancel={(download) => void controlDownload(download, 'cancel')}
                                />
                            )}
                        </>
                    ) : (
                        <div className="movie-profile-empty">
                            <p>Create a Video Local Media Profile for The Daily Wire before downloading a movie or extra.</p>
                            <Link className="btn" to={addLocalMediaProfilePath({video: 'movies', siteKey: localMovie?.site?.key ?? DAILYWIRE_SOURCE_KEY, from: movie.title})}>Create profile</Link>
                        </div>
                    )}
                </aside>
            </div>

            {collectionsExtras && movieExtras.length > 0 && (
                <section className="movie-extras" aria-labelledby="movie-extras-title">
                    <div className="movie-section-heading">
                        <div>
                            <h2 id="movie-extras-title">Extras</h2>
                            <p>{localMovie ? 'Extras available for this movie.' : 'Extra content available for this movie.'}</p>
                        </div>
                        <span>{movieExtras.length}</span>
                    </div>
                    <div className="movie-extra-grid">
                        {movieExtras.map((extra) => {
                            const thumbnail = toImageUrl(extra.thumbnailLandscapePath || extra.backgroundImagePath)
                            const isFeatured = featuredTrailer?.slug === extra.slug
                            const download = extraDownloadsBySlug.get(extra.slug)
                            return (
                                <article className="movie-extra-card" key={extra.id ?? extra.slug}>
                                    <div className="movie-extra-art">
                                        {thumbnail
                                            ? <img src={thumbnail} alt=""/>
                                            : <FontAwesomeIcon icon={faIcon('fass', 'film')}/>
                                        }
                                        <span>{movieExtraTypeLabel(extra.movieExtraType)}</span>
                                    </div>
                                    <div className="movie-extra-copy">
                                        <div>
                                            <strong>{extra.title}</strong>
                                            <small>
                                                {[formatDuration(extra.duration), isFeatured ? 'Featured trailer' : null].filter(Boolean).join(' • ') || 'Movie extra'}
                                            </small>
                                        </div>
                                        <div className="movie-extra-actions">
                                            {extra.sharingUrl && (
                                                <a className="btn btn-icon" href={extra.sharingUrl} target="_blank" rel="noreferrer" aria-label={`Watch ${extra.title}`} title={`Watch on ${sourceName}`}>
                                                    <FontAwesomeIcon icon={faIcon('fass', 'play')}/>
                                                </a>
                                            )}
                                            <MovieDownloadControl
                                                download={download}
                                                label="Download"
                                                progressLabel={extra.title}
                                                queueing={submitting === `extra:${extra.slug}`}
                                                disabled={submitting !== null || addingMovie || !profileId}
                                                controlBusy={controlBusy}
                                                starts={downloadStarts}
                                                onStart={() => void startExtraDownload(extra)}
                                                onOpenLog={setLogDownloadId}
                                                onRetry={(download) => void controlDownload(download, 'retry')}
                                                onCancel={(download) => void controlDownload(download, 'cancel')}
                                            />
                                        </div>
                                    </div>
                                </article>
                            )
                        })}
                    </div>
                </section>
            )}

            {!!downloads?.length && (
                <section className="movie-downloads" aria-labelledby="movie-downloads-title">
                    <h2 id="movie-downloads-title">Downloads</h2>
                    {downloads.map((download) => (
                        <div className="movie-download-row" key={download.id}>
                            <div>
                                <strong>{download.type === 'movie_extra' ? movieExtraTypeLabel(download.movieExtraType) : 'Movie'} · {download.localMediaProfileName}</strong>
                                <small>{download.mediaTitle && download.type === 'movie_extra' ? `${download.mediaTitle} • ` : ''}{download.formatDownloaded || download.preferredFormat || 'Waiting for format'}</small>
                            </div>
                            <DownloadProgressStatus presentation={download.presentation}/>
                        </div>
                    ))}
                </section>
            )}

            <DownloadLogDialog row={logDownload} onClose={() => setLogDownloadId(null)}/>

            <ActionConfirmDialogue
                open={deleteDownloadsConfirm && Boolean(localMovie)}
                operationDefinition={frontendOperationDefinitions[redownloadAfterDelete ? 'movie.redownload_media' : 'movie.delete_downloads']}
                onStartingChange={onStartingChange(redownloadAfterDelete ? 'movie.redownload_media' : 'movie.delete_downloads')}
                requestPath={`/movies/${encodeURIComponent(slug || '')}/${redownloadAfterDelete ? 'redownload-media' : 'delete-downloads'}`}
                resourceLabel={movie.title}
                title="Delete downloads"
                onDismiss={() => setDeleteDownloadsConfirm(false)}
                icon={faIcon('fass', 'trash')}
                iconTone="danger"
                confirmLabel={redownloadAfterDelete ? 'Delete and re-download' : 'Delete downloads'}
                disabled={deleteDownloadsBusy || !hasDownloadedMedia}
            >
                <p>
                    Delete every downloaded file for "{movie.title}", including the main movie and movie extras.
                </p>
                {!deletesFiles ? <FilesStayNote/> : (
                    <RedownloadSwitch
                        label="Re-download the deleted files"
                        checked={redownloadAfterDelete}
                        onChange={setRedownloadAfterDelete}
                        help={redownloadAfterDelete
                            ? 'VODLoft downloads each deleted file again right away. Media that has never been downloaded will not be added.'
                            : 'The files are not downloaded again until you download them yourself.'}
                    />
                )}
            </ActionConfirmDialogue>

            <ConfirmDialog
                open={confirmDelete && Boolean(localMovie)}
                title="Delete movie"
                onDismiss={() => {
                    if (!deleting) setConfirmDelete(false)
                }}
                icon={faIcon('fass', 'trash')}
                iconTone="danger"
                dismissOnOverlayClick={!deleting}
                cancelButton={{disabled: deleting}}
                confirmButton={{
                    label: deleting ? 'Deleting…' : 'Delete',
                    onClick: deleteMovie,
                    className: 'btn btn-danger',
                    disabled: deleting,
                }}
            >
                <p>
                    Are you sure you want to delete "{movie.title}" from VODLoft? This removes the movie, its
                    indexed extras, and their download history from the VODLoft database. Downloaded files
                    already on disk are not removed.
                </p>
            </ConfirmDialog>
        </section>
    )
}
