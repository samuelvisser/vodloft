import type {TaskOperationRead} from '../types/schemas/operation'
import SourceBadge from '../components/Source/SourceBadge'
import {useEffect, useMemo, useRef, useState} from 'react'
import {useSearchParams} from 'react-router-dom'
import {useQueryClient} from '@tanstack/react-query'
import toast from '../lib/toast'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {Column, DataTable, DataTableAction} from '../components/DataTable/DataTable'
import DownloadLogDialog from '../components/MediaDownload/DownloadLogDialog'
import ConfirmDialog from '../components/ConfirmDialog/ConfirmDialog'
import {useActiveOperation} from '../components/OperationNotifier/OperationNotifier'
import PageSubtitle from '../components/common/PageSubtitle'
import DownloadProgressStatus from '../components/DownloadProgress/DownloadProgressStatus'
import QuickDownloadsInProgressBox from '../components/QuickDownload/QuickDownloadsInProgressBox'
import ProgressButton from '../components/common/ProgressButton'
import {frontendOperationDefinitions} from '../lib/operationDefinitions'
import {useControlOperation, useStartOperation} from '../lib/operations'
import {applyMediaDownloadQueuePositions, useMediaDownloadsCollection} from '../lib/queries'
import {useFilterChipPress} from '../lib/useFilterChipPress'
import {workingPresentation} from '../lib/progressPresentation'
import {presentOperationProgress} from '../lib/operationProgress'
import {faIcon} from '../icons/faIcon'
import {startLabel, useDownloadStarts} from '../lib/downloadStarts'
import {refreshFrontendPuller} from '../lib/puller'
import {
    DEFAULT_DOWNLOAD_STATUS_FILTER,
    DOWNLOAD_STATUS_FILTER_OPTIONS,
    DownloadStatusFilterOption,
    downloadStatusFilterFromSearchParams,
    downloadStatusFiltersToSearchParams,
    downloadStatusesForApi,
} from '../lib/downloadStatusFilters'
import {MediaDownloadStatusReg} from '../types/media_download'
import {MediaDownloadViewRead} from '../types/schemas/media_download'
import {formatBytes} from '../utils/formatting'
import {getErrorMessageFromResponse} from '../utils/helpers'
import {movieExtraTypeLabel} from '../utils/movieExtras'
import './DownloadsPage.css'
import {apiUrl} from '../lib/api'
import {useDocumentTitle} from '../lib/useDocumentTitle'
import {useDeletesFiles} from '../lib/fileChanges'

type BulkAction = 'retry' | 'cancel' | 'delete-unavailable'

/** A bulk action between the click and the server accepting its operation. */
type BulkActionStart = {
    controller: AbortController
    cancelRequested: boolean
}

const DOWNLOAD_PAGE_SIZE = 50

function formatDateTime(value: Date | null | undefined): string {
    if (!value) return '—'
    try {
        return value.toLocaleString()
    } catch {
        return String(value)
    }
}

/** The timestamp to show for a download row: when it finished, otherwise when its record was created. */
function rowTimestamp(row: MediaDownloadViewRead): Date | null {
    return row.finishedAt ?? row.createdAt ?? null
}

function rowTitle(row: MediaDownloadViewRead): string {
    return row.mediaTitle ?? row.movieTitle ?? row.episodeTitle ?? 'Unknown media'
}

function mediaTypeLabel(type: string, movieExtraType?: string | null): string {
    if (type === 'movie') return 'Movie'
    if (type === 'movie_extra') return movieExtraTypeLabel(movieExtraType)
    if (type === 'episode') return 'Episode'
    return type ? type.replace(/_/g, ' ').replace(/^./, (char) => char.toUpperCase()) : 'Media'
}

function rowContext(row: MediaDownloadViewRead): string {
    if (row.type === 'movie' || row.type === 'movie_extra') return mediaTypeLabel(row.type, row.movieExtraType)
    return row.collectionTitle ?? mediaTypeLabel(String(row.type))
}

function setsEqual(a: Set<string>, b: Set<string>): boolean {
    if (a.size !== b.size) return false
    for (const v of a) if (!b.has(v)) return false
    return true
}


function StatusCell({row}: {row: MediaDownloadViewRead}) {
    return <DownloadProgressStatus presentation={row.presentation} compact/>
}

function isRetryableDownload(row: MediaDownloadViewRead): boolean {
    return row.presentation.canRetry
}

function isRedownloadableDownload(row: MediaDownloadViewRead): boolean {
    const status = String(row.downloadStatus)
    return status === 'downloaded' || status === 'redownloaded'
}

function isCancellableDownload(row: MediaDownloadViewRead): boolean {
    return row.presentation.canCancel
}

function isDeletableDownload(row: MediaDownloadViewRead): boolean {
    return row.artifactStatus === 'absent' || row.artifactStatus === 'missing'
}

export default function DownloadsPage() {
    useDocumentTitle('Downloads')
    // Download only replaces no file, so a finished download is not downloaded again.
    const replacesFiles = useDeletesFiles()
    const [searchParams, setSearchParams] = useSearchParams()
    const qc = useQueryClient()
    const startOperation = useStartOperation()
    const controlOperation = useControlOperation()
    const filterPress = useFilterChipPress()
    const loadMoreRef = useRef<HTMLDivElement | null>(null)
    const [logRow, setLogRow] = useState<MediaDownloadViewRead | null>(null)
    const [deleteRow, setDeleteRow] = useState<MediaDownloadViewRead | null>(null)
    const [deleteBusy, setDeleteBusy] = useState(false)
    const [bulkDeleteConfirmOpen, setBulkDeleteConfirmOpen] = useState(false)
    const [statusFilter, setStatusFilter] = useState<Set<string>>(
        () => downloadStatusFilterFromSearchParams(searchParams),
    )
    const [bulkActionStarting, setBulkActionStarting] = useState<BulkAction | null>(null)
    const [bulkControlBusy, setBulkControlBusy] = useState<string | null>(null)
    const [bulkStartCanceling, setBulkStartCanceling] = useState(false)
    const bulkStartRef = useRef<BulkActionStart | null>(null)
    const selectedStatuses = useMemo(
        () => downloadStatusesForApi(statusFilter),
        [statusFilter],
    )
    const downloadsQuery = useMediaDownloadsCollection({
        statuses: selectedStatuses,
        order: 'workflow',
        initialCount: DOWNLOAD_PAGE_SIZE,
        batchSize: DOWNLOAD_PAGE_SIZE,
        enabled: statusFilter.size > 0,
    })
    const downloadStarts = useDownloadStarts()
    const downloads = downloadsQuery.data
    const error = downloadsQuery.error
    const loadingDownloads = downloads.length === 0 && downloadsQuery.isPending

    const retryAllOperation = useActiveOperation('media_download.bulk_retry', 'media_download')
    const cancelAllOperation = useActiveOperation('media_download.bulk_cancel', 'media_download')
    const deleteUnavailableOperation = useActiveOperation('media_download.bulk_delete_unavailable', 'media_download')

    const applyStatusFilter = (next: Set<string>, replace = false) => {
        setStatusFilter(next)
        setSearchParams(downloadStatusFiltersToSearchParams(next), {replace})
    }

    const toggleStatusFilter = (option: DownloadStatusFilterOption) => {
        const next = new Set(statusFilter)
        const enabled = option.statuses.every((status) => next.has(status))
        for (const status of option.statuses) {
            if (enabled) next.delete(status)
            else next.add(status)
        }
        applyStatusFilter(next)
    }

    const pressStatusFilter = (option: DownloadStatusFilterOption) => {
        filterPress.press(
            option.value,
            () => toggleStatusFilter(option),
            () => applyStatusFilter(new Set(option.statuses)),
        )
    }

    useEffect(() => {
        const next = downloadStatusFilterFromSearchParams(searchParams)
        setStatusFilter((current) => setsEqual(current, next) ? current : next)
    }, [searchParams])

    useEffect(() => {
        const element = loadMoreRef.current
        if (!element || !downloadsQuery.hasNextPage) return

        const observer = new IntersectionObserver(
            (entries) => {
                if (entries.some((entry) => entry.isIntersecting) && !downloadsQuery.isFetching) {
                    void downloadsQuery.fetchNextPage()
                }
            },
            {rootMargin: '400px 0px'},
        )
        observer.observe(element)
        return () => observer.disconnect()
    }, [
        downloadsQuery.fetchNextPage,
        downloadsQuery.hasNextPage,
        downloadsQuery.isFetching,
    ])

    const retryableCount = downloadsQuery.actions.retry ?? 0
    const cancellableCount = downloadsQuery.actions.cancel ?? 0
    const deletableCount = downloadsQuery.actions['delete-unavailable'] ?? 0

    const bulkOperationActive = Boolean(
        retryAllOperation
        || cancelAllOperation
        || deleteUnavailableOperation
        || bulkActionStarting,
    )
    const showActionRow = Boolean(
        retryableCount
        || cancellableCount
        || deletableCount
        || retryAllOperation
        || cancelAllOperation
        || deleteUnavailableOperation,
    )

    const prioritize = async (row: MediaDownloadViewRead) => {
        try {
            const base = apiUrl()
            const r = await fetch(`${base}/media-downloads/${row.id}/prioritize`, {
                method: 'POST',
                credentials: 'include',
            })
            if (!r.ok) {
                const {error: message} = await getErrorMessageFromResponse(r)
                toast.error(message || 'Could not prioritize the download')
            } else {
                const result = await r.json() as {queuePositions?: Record<number, number>}
                if (result.queuePositions) applyMediaDownloadQueuePositions(qc, result.queuePositions)
                toast.success('Download prioritized')
            }
        } catch {
            toast.error('Could not prioritize the download')
        }
        await qc.invalidateQueries({queryKey: ['mediaDownloads']})
        await qc.invalidateQueries({queryKey: ['mediaDownloadsView']})
        if (row.episodeSlug) await qc.invalidateQueries({queryKey: ['episodeDownloads', row.episodeSlug]})
        if (row.movieSlug) await qc.invalidateQueries({queryKey: ['movieDownloads', row.movieSlug]})
        if (row.type === 'video') await qc.invalidateQueries({queryKey: ['videoDownloads', row.mediaItemId]})
        if (row.collectionSlug) await qc.invalidateQueries({queryKey: ['collectionDownloads', row.collectionSlug]})
    }

    const retryRequest = async (row: MediaDownloadViewRead): Promise<string | null> => {
        try {
            const base = apiUrl()
            const r = await fetch(`${base}/media-downloads/${row.id}/retry`, {
                method: 'POST',
                credentials: 'include',
            })
            if (!r.ok) {
                const {error: message} = await getErrorMessageFromResponse(r)
                return message || 'Could not retry the download'
            }
            return null
        } catch {
            return 'Could not retry the download'
        }
    }

    const retry = (row: MediaDownloadViewRead) => downloadStarts.start(
        row,
        startLabel(row),
        async () => {
            const message = await retryRequest(row)
            if (message) toast.error(message)
            await refreshDownloadQueries(row)
            return message === null
        },
        () => sendCancel(row),
    )

    const refreshDownloadQueries = async (row: MediaDownloadViewRead) => {
        void refreshFrontendPuller(qc)
        await qc.invalidateQueries({queryKey: ['mediaDownloads']})
        await qc.invalidateQueries({queryKey: ['mediaDownloadsView']})
        if (row.episodeSlug) await qc.invalidateQueries({queryKey: ['episodeDownloads', row.episodeSlug]})
        if (row.movieSlug) await qc.invalidateQueries({queryKey: ['movieDownloads', row.movieSlug]})
        if (row.type === 'video') await qc.invalidateQueries({queryKey: ['videoDownloads', row.mediaItemId]})
        if (row.collectionSlug) await qc.invalidateQueries({queryKey: ['collectionDownloads', row.collectionSlug]})
    }

    const cancel = (row: MediaDownloadViewRead) => downloadStarts.cancel(row, () => sendCancel(row))

    const sendCancel = async (row: MediaDownloadViewRead) => {
        try {
            const base = apiUrl()
            const r = await fetch(`${base}/media-downloads/${row.id}/cancel`, {method: 'POST', credentials: 'include'})
            if (!r.ok) {
                const {error: message} = await getErrorMessageFromResponse(r)
                toast.error(message || 'Could not cancel the download')
            }
        } catch {
            toast.error('Could not cancel the download')
        }
        await refreshDownloadQueries(row)
    }

    const deleteUnavailable = async () => {
        if (!deleteRow || deleteBusy) return
        setDeleteBusy(true)
        try {
            const base = apiUrl()
            const r = await fetch(`${base}/media-downloads/${deleteRow.id}`, {
                method: 'DELETE',
                credentials: 'include',
            })
            if (!r.ok) {
                const {error: message} = await getErrorMessageFromResponse(r)
                toast.error(message || 'Could not delete the download item')
                return
            }

            const row = deleteRow
            setDeleteRow(null)
            await qc.invalidateQueries({queryKey: ['mediaDownloads']})
            await qc.invalidateQueries({queryKey: ['mediaDownloadsView']})
            if (row.episodeSlug) await qc.invalidateQueries({queryKey: ['episodeDownloads', row.episodeSlug]})
            if (row.movieSlug) await qc.invalidateQueries({queryKey: ['movieDownloads', row.movieSlug]})
            if (row.type === 'video') await qc.invalidateQueries({queryKey: ['videoDownloads', row.mediaItemId]})
        } catch {
            toast.error('Could not delete the download item')
        } finally {
            setDeleteBusy(false)
        }
    }

    const startBulkAction = async (action: BulkAction) => {
        const expectedCount = action === 'retry'
            ? retryableCount
            : action === 'cancel'
                ? cancellableCount
                : deletableCount
        if (!expectedCount || bulkOperationActive) return

        const start: BulkActionStart = {controller: new AbortController(), cancelRequested: false}
        bulkStartRef.current = start
        setBulkActionStarting(action)
        try {
            const base = apiUrl()
            const params = new URLSearchParams({action})
            for (const status of selectedStatuses ?? []) params.append('status', status)
            const idsResponse = await fetch(
                `${base}/media-downloads/as-view/action-ids?${params}`,
                {credentials: 'include', signal: start.controller.signal},
            )
            if (!idsResponse.ok) {
                const {error: message} = await getErrorMessageFromResponse(idsResponse)
                throw new Error(message || 'Could not resolve the filtered downloads')
            }
            const mediaDownloadIds = await idsResponse.json() as number[]
            if (start.cancelRequested || !mediaDownloadIds.length) return

            // The request is not aborted: the server creates the operation even
            // if the browser stops waiting, and its ID is needed to cancel it.
            const accepted = await startOperation(`${base}/media-downloads/bulk/${action}`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({mediaDownloadIds}),
            })
            if (start.cancelRequested) {
                try {
                    await controlOperation(accepted.operationId, 'cancel')
                } catch (controlError) {
                    toast.error(
                        controlError instanceof Error && controlError.message
                            ? controlError.message
                            : 'Could not stop the bulk action',
                    )
                }
            }
        } catch (actionError) {
            if (start.cancelRequested) return
            const fallback = action === 'retry'
                ? 'Could not retry the selected downloads'
                : action === 'cancel'
                    ? 'Could not cancel the selected downloads'
                    : 'Could not delete the selected download items'
            toast.error(actionError instanceof Error && actionError.message ? actionError.message : fallback)
        } finally {
            bulkStartRef.current = null
            setBulkActionStarting(null)
            setBulkStartCanceling(false)
        }
    }

    const cancelStartingBulkAction = () => {
        const start = bulkStartRef.current
        if (!start || start.cancelRequested) return
        start.cancelRequested = true
        start.controller.abort()
        setBulkStartCanceling(true)
    }

    const bulkCancelControl = (action: BulkAction, operation: TaskOperationRead | undefined) => ({
        // The page tracks the bulk operation itself, so it hands the button the
        // same batch progress that movie and profile re-downloads show.
        presentation: operation
            ? presentOperationProgress(operation)
            : bulkStartCanceling && bulkActionStarting === action
                ? workingPresentation('Canceling')
                : undefined,
        onCancel: operation
            ? () => void cancelBulkOperation(operation)
            : bulkActionStarting === action ? cancelStartingBulkAction : undefined,
        cancelDisabled: operation ? bulkControlBusy === operation.id : bulkStartCanceling,
    })

    const cancelBulkOperation = async (operation: TaskOperationRead) => {
        if (bulkControlBusy) return
        setBulkControlBusy(operation.id)
        try {
            await controlOperation(operation.id, 'cancel')
        } catch (controlError) {
            toast.error(
                controlError instanceof Error && controlError.message
                    ? controlError.message
                    : 'Could not stop the bulk action',
            )
        } finally {
            setBulkControlBusy(null)
        }
    }

    const columns: Column<MediaDownloadViewRead>[] = [
        {
            header: 'Media',
            cell: (row) => (
                <div>
                    <div>{rowTitle(row)}</div>
                    <div style={{color: 'var(--muted, #777)', fontSize: '0.85rem'}}>{rowContext(row)}</div>
                    <SourceBadge sourceKey={row.sourceKey}/>
                </div>
            ),
            dataLabel: 'Media',
            mobileHidden: true,
            sortAccessor: (row) => rowTitle(row),
            width: '18%',
        },
        {
            header: 'Profile',
            accessor: (row) => row.localMediaProfileName ?? '—',
            dataLabel: 'Profile',
            sortAccessor: (row) => row.localMediaProfileName,
            width: '14%',
        },
        {
            header: 'Format',
            cell: (row) => <span className="downloads-format-value">{row.formatDownloaded ?? '—'}</span>,
            align: 'center',
            dataLabel: 'Format',
            sortAccessor: (row) => row.formatDownloaded,
            width: '9%',
        },
        {
            header: 'Status',
            cell: (row) => <StatusCell row={row}/>,
            dataLabel: 'Status',
            sortAccessor: (row) => MediaDownloadStatusReg.getLabelLoose(String(row.downloadStatus)),
        },
        {
            header: 'Size',
            accessor: (row) => formatBytes(row.artifactSizeBytes) || '—',
            align: 'right',
            dataLabel: 'Size',
            sortAccessor: (row) => row.artifactSizeBytes,
            width: '10%',
        },
        {
            header: 'Updated',
            accessor: (row) => formatDateTime(rowTimestamp(row)),
            dataLabel: 'Updated',
            sortAccessor: (row) => rowTimestamp(row),
            width: '16%',
        },
    ]

    return (
        <section className="view" aria-labelledby="downloads-title">
            <div className="view-header">
                <h1 id="downloads-title">Downloads</h1>
                <PageSubtitle summary={<>All media downloads: queued, running, finished, failed and not downloaded.</>}>
                    <p>
                        Every episode and movie download shows up here, one row per Local Media Profile.
                        Running downloads report live progress; failed ones show the error and can be retried.
                        Records without a file or active queue item are marked Not downloaded and can also be retried.
                        Download records are persistent history; any record whose artifact is Absent or Missing can be deleted individually or in bulk, regardless of its download status.
                    </p>
                    <p>
                        Quick downloads that are still running show in a box above the list. They never go into the library,
                        so they are managed on the Quick download page.
                    </p>
                </PageSubtitle>
            </div>
            <QuickDownloadsInProgressBox/>
            <div className="downloads-filter-row">
                <div className="filter-chip-group" role="group" aria-label="Filter downloads by status">
                    {DOWNLOAD_STATUS_FILTER_OPTIONS.map((option) => (
                    <button
                        key={option.value}
                        type="button"
                        className="filter-chip"
                        aria-pressed={option.statuses.every((status) => statusFilter.has(status))}
                        onClick={() => pressStatusFilter(option)}
                    >
                        {option.label}
                    </button>
                    ))}
                    {!setsEqual(statusFilter, DEFAULT_DOWNLOAD_STATUS_FILTER) && (
                    <button
                        type="button"
                        className="filter-chip-reset"
                        onClick={() => {
                            filterPress.reset()
                            applyStatusFilter(new Set(DEFAULT_DOWNLOAD_STATUS_FILTER), true)
                        }}
                    >
                        Reset filters
                    </button>
                    )}
                </div>
                <strong className="downloads-view-count">
                    {downloadsQuery.total.toLocaleString()} {downloadsQuery.total === 1 ? 'download' : 'downloads'}
                </strong>
            </div>
            {showActionRow && (
                <div className="downloads-action-row" role="group" aria-label="Actions for filtered downloads">
                    {(retryableCount > 0 || retryAllOperation || bulkActionStarting === 'retry') && (
                        <ProgressButton
                            definition={frontendOperationDefinitions['media_download.bulk_retry']}
                            label="Retry all"
                            icon={faIcon('fass', 'rotate-right')}
                            onClick={() => void startBulkAction('retry')}
                            disabled={bulkOperationActive && !retryAllOperation && bulkActionStarting !== 'retry'}
                            primary={false}
                            starting={bulkActionStarting === 'retry'}
                            active={retryAllOperation !== undefined}
                            ariaLabel={`Retry ${retryableCount} filtered retryable downloads`}
                            {...bulkCancelControl('retry', retryAllOperation)}
                            cancelLabel="Cancel retry all"
                        />
                    )}
                    {(cancellableCount > 0 || cancelAllOperation || bulkActionStarting === 'cancel') && (
                        <ProgressButton
                            definition={frontendOperationDefinitions['media_download.bulk_cancel']}
                            label="Cancel all"
                            icon={faIcon('fass', 'ban')}
                            onClick={() => void startBulkAction('cancel')}
                            disabled={bulkOperationActive && !cancelAllOperation && bulkActionStarting !== 'cancel'}
                            primary={false}
                            starting={bulkActionStarting === 'cancel'}
                            active={cancelAllOperation !== undefined}
                            ariaLabel={`Cancel ${cancellableCount} filtered active downloads`}
                            {...bulkCancelControl('cancel', cancelAllOperation)}
                            cancelLabel="Stop cancel all"
                        />
                    )}
                    {(deletableCount > 0 || deleteUnavailableOperation || bulkActionStarting === 'delete-unavailable') && (
                        <ProgressButton
                            definition={frontendOperationDefinitions['media_download.bulk_delete_unavailable']}
                            label="Delete unavailable"
                            icon={faIcon('fass', 'trash')}
                            onClick={() => setBulkDeleteConfirmOpen(true)}
                            disabled={bulkOperationActive && !deleteUnavailableOperation && bulkActionStarting !== 'delete-unavailable'}
                            primary={false}
                            starting={bulkActionStarting === 'delete-unavailable'}
                            active={deleteUnavailableOperation !== undefined}
                            ariaLabel={`Delete ${deletableCount} filtered unavailable download records`}
                            {...bulkCancelControl('delete-unavailable', deleteUnavailableOperation)}
                            cancelLabel="Stop deleting unavailable download records"
                        />
                    )}
                </div>
            )}
            <div className="form-row">
                <DataTable<MediaDownloadViewRead>
                    ariaLabel="Media downloads"
                    columns={columns}
                    data={downloads.map(downloadStarts.present)}
                    className="table downloads-table"
                    wrapperClassName="table-wrapper downloads-table-wrapper"
                    loading={loadingDownloads}
                    loadingMessage={
                        <span className="downloads-table-loading" role="status" aria-label="Loading downloads">
                            <FontAwesomeIcon icon={faIcon('fass', 'spinner')} spin aria-hidden="true"/>
                        </span>
                    }
                    error={error}
                    emptyMessage={
                        downloads.length > 0
                            ? 'No downloads match the selected filters.'
                            : "No downloads here. Start one from an episode or movie page."
                    }
                    rowKey={(row) => row.id}
                    rowAriaLabel={(row) => `${rowTitle(row)} (${row.localMediaProfileName})`}
                    mobileSummary={(row) => (
                        <>
                            <span className="mobile-summary-title">{rowTitle(row)}</span>
                            <span className="mobile-summary-subtitle">{rowContext(row)}</span>
                            <DownloadProgressStatus presentation={row.presentation} compact details={false}/>
                            <span className="mobile-summary-meta">
                                <span>{formatBytes(row.artifactSizeBytes)}</span>
                                <span>{row.formatDownloaded ?? 'Unknown format'}</span>
                            </span>
                        </>
                    )}
                    mobileRowActionLabel="Open media"
                    rowHref={(row) => {
                        if (row.movieSlug) return `/movie/${row.movieSlug}`
                        if (row.type === 'video') return `/video/${row.mediaItemId}`
                        if (row.collectionSlug && row.episodeSlug) return `/collection/${row.collectionSlug}/episode/${row.episodeSlug}`
                        return undefined
                    }}
                    actions={(row) => {
                        const status = String(row.downloadStatus)
                        const actions: DataTableAction<MediaDownloadViewRead>[] = [
                            {
                                onClick: (r) => setLogRow(r),
                                icon: faIcon('fass', 'file-lines'),
                                text: 'View log',
                                classes: 'btn',
                            },
                        ]
                        if (status === 'not_downloaded') {
                            actions.push({
                                onClick: () => void retry(row),
                                icon: faIcon('fass', 'download'),
                                text: 'Download',
                                classes: 'btn',
                            })
                        } else if (status === 'pending') {
                            actions.push({
                                onClick: () => void prioritize(row),
                                icon: faIcon('fass', 'arrow-up'),
                                text: 'Prioritize',
                                classes: 'btn',
                            })
                        } else if ((isRetryableDownload(row) || isRedownloadableDownload(row)) && (replacesFiles || !isRedownloadableDownload(row))) {
                            actions.push({
                                onClick: () => void retry(row),
                                icon: faIcon('fass', 'rotate-right'),
                                text: isRedownloadableDownload(row) ? 'Re-download' : 'Retry',
                                classes: 'btn',
                            })
                        }
                        if (isCancellableDownload(row)) {
                            actions.push({
                                onClick: () => void cancel(row),
                                icon: faIcon('fass', 'ban'),
                                text: 'Cancel',
                                classes: 'btn',
                            })
                        }
                        if (isDeletableDownload(row)) {
                            actions.push({
                                onClick: () => setDeleteRow(row),
                                icon: faIcon('fass', 'trash'),
                                text: 'Delete',
                                classes: 'btn btn-danger',
                            })
                        }
                        return actions
                    }}
                />
                <div ref={loadMoreRef} className="infinite-scroll-sentinel" aria-hidden="true"/>
                {downloadsQuery.hasNextPage && (
                    <div className="downloads-table-loading" role="status">
                        <FontAwesomeIcon
                            className="vl-progress-icon"
                            icon={faIcon('fass', 'spinner')}
                            spin={downloadsQuery.isFetchingNextPage}
                        />
                        {downloadsQuery.isFetchingNextPage ? 'Loading more downloads...' : 'More downloads available'}
                    </div>
                )}
            </div>
            <DownloadLogDialog row={logRow} onClose={() => setLogRow(null)}/>
            <ConfirmDialog
                open={bulkDeleteConfirmOpen}
                title="Delete download records"
                onDismiss={() => setBulkDeleteConfirmOpen(false)}
                icon={faIcon('fass', 'trash')}
                iconTone="danger"
                confirmButton={{
                    label: 'Delete',
                    onClick: async () => {
                        setBulkDeleteConfirmOpen(false)
                        await startBulkAction('delete-unavailable')
                    },
                    className: 'btn btn-danger',
                }}
            >
                <p>
                    Delete {deletableCount} filtered {deletableCount === 1 ? 'record' : 'records'} whose artifact is Absent or Missing?
                    VODLoft will verify that no artifact is available before deleting each download record.
                    Records with an available artifact will be kept.
                </p>
            </ConfirmDialog>
            <ConfirmDialog
                open={deleteRow !== null}
                title="Delete download record"
                onDismiss={() => {
                    if (!deleteBusy) setDeleteRow(null)
                }}
                icon={faIcon('fass', 'trash')}
                iconTone="danger"
                confirmButton={{
                    label: deleteBusy ? 'Deleting…' : 'Delete',
                    onClick: deleteUnavailable,
                    className: 'btn btn-danger',
                    disabled: deleteBusy,
                    icon: deleteBusy ? faIcon('fass', 'spinner') : undefined,
                    iconSpin: deleteBusy,
                }}
                cancelButton={{disabled: deleteBusy}}
                dismissOnOverlayClick={!deleteBusy}
            >
                <p>
                    Delete the download record for &quot;{deleteRow ? rowTitle(deleteRow) : ''}&quot;?
                    VODLoft will verify that no artifact is available before removing its history record.
                </p>
            </ConfirmDialog>
        </section>
    )
}