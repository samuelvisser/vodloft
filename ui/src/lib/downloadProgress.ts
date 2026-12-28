import type {MediaDownloadDomainViewRead} from '../types/schemas/media_download'
import type {TaskOperationRead} from '../types/schemas/operation'
import type {DownloadPresentation, ProgressPresentation} from '../types/progress'
import {DownloadExecutionSchema, type DownloadExecution, type DownloadStage} from '../types/schemas/download_execution'
import {formatBytes} from '../utils/formatting'
import {waitingPresentation, workingPresentation} from './progressPresentation'
import {faIcon} from '../icons/faIcon'
import {planSteps} from './progressPlan'

export const ACTIVE_OPERATION_STATUSES = new Set(['QUEUED', 'RUNNING', 'WAITING'])

type DownloadWaitState = {
    reason?: string
    message?: string
    until?: number | null
}

const ACTIVITIES: Record<string, string> = {
    prepare: 'Preparing', authorize: 'Authorizing', resolve_playback: 'Resolving playback',
    inspect_stream: 'Inspecting stream', plan_outputs: 'Preparing outputs',
    download_media: 'Downloading', remux: 'Remuxing media', convert_audio: 'Converting video to M4A',
    embed_artwork: 'Embedding thumbnail', embed_metadata: 'Embedding metadata',
    embed_artwork_metadata: 'Embedding artwork and metadata',
    embed_subtitles: 'Embedding subtitles',
    embed_artwork_subtitles: 'Embedding thumbnail and subtitles',
    embed_metadata_subtitles: 'Embedding metadata and subtitles',
    embed_artwork_metadata_subtitles: 'Embedding artwork, metadata and subtitles',
    publish_media: 'Moving media into the library', verify: 'Verifying files', finalize: 'Finalizing',
}
export function downloadExecution(operation?: TaskOperationRead): DownloadExecution | undefined {
    const parsed = DownloadExecutionSchema.safeParse(operation?.progressMeta?.download)
    return parsed.success ? parsed.data : undefined
}

export function activityLabel(stage: Pick<DownloadStage, 'code' | 'asset_id'>): string {
    const asset = stage.asset_id === 'artwork' ? 'thumbnail' : stage.asset_id === 'nfo' ? 'NFO metadata'
        : stage.asset_id?.startsWith('subtitle_') ? 'subtitles' : 'sidecar'
    if (stage.code === 'download_sidecar') return `Downloading ${asset}`
    if (stage.code === 'generate_sidecar') return `Generating ${asset}`
    if (stage.code === 'publish_sidecar') return `Publishing ${asset}`
    return ACTIVITIES[stage.code] || 'Processing'
}

function terminal(status: string, label: string, detail: string, outcome?: ProgressPresentation['outcome']): DownloadPresentation {
    return {
        status, mode: 'terminal', active: false, percent: null, label, detail, outcome,
        icon: faIcon('fass', outcome === 'success' ? 'circle-check' : outcome === 'error' ? 'triangle-exclamation' : outcome === 'locked' ? 'lock' : 'download'),
        canCancel: false, canRetry: status !== 'not_downloaded' && status !== 'locked',
    }
}

export function isPublicationDelayWait(operation?: TaskOperationRead): boolean {
    if (operation?.status !== 'WAITING') return false

    const execution = downloadExecution(operation)
    const main = execution?.stages.find(stage => stage.id === execution.main_activity)
    const wait = (main?.wait || operation.progressMeta?.wait_state) as DownloadWaitState | undefined
    return wait?.reason === 'publication_delay'
}

function formatCheckDate(value: Date | string): string {
    return new Date(value).toLocaleDateString(undefined, {month: 'short', day: 'numeric'})
}

/** Media the Source keeps for members or subscribers: VODLoft does not retry it, and it is not an error. */
/** The Site a failed download's operation says to sign in on, as the download task left it in its result. */
function operationSignIn(operation?: TaskOperationRead): {siteKey: string, siteName: string} | null {
    const signIn = operation?.result?.data?.sign_in as {site_key?: unknown, site_name?: unknown} | undefined
    return typeof signIn?.site_key === 'string' && typeof signIn.site_name === 'string'
        ? {siteKey: signIn.site_key, siteName: signIn.site_name}
        : null
}

/** A failed download: why, with the Site to sign in on when the Site wanted someone signed in. */
function failed(error: string, signIn: {siteKey: string, siteName: string} | null): DownloadPresentation {
    return {...terminal('error', 'Failed', error, 'error'), signIn}
}

function lockedPresentation(download: MediaDownloadDomainViewRead): DownloadPresentation {
    const check = download.accessCheckAt
        ? ` VODLoft checks again on ${formatCheckDate(download.accessCheckAt)}.`
        : ' VODLoft tries again when you ask it to check again, or sign in with that access.'
    const detail = `${download.accessDescription ?? 'Only members or subscribers can watch this.'}${check}`
    return {
        ...terminal('locked', download.accessLabel ? `Locked: ${download.accessLabel}` : 'Locked', detail, 'locked'),
        compactLabel: 'Locked',
    }
}

export function presentDownloadProgress(download?: MediaDownloadDomainViewRead, operation?: TaskOperationRead, starting = false): DownloadPresentation {
    if (starting) return {status: 'preparing', ...workingPresentation('Starting', 'Starting the requested download.')}
    if (operation && ACTIVE_OPERATION_STATUSES.has(operation.status)) {
        const execution = downloadExecution(operation)
        return {...presentActiveDownload(operation, execution), steps: execution && planSteps(execution.stages, activityLabel)}
    }
    return presentSettledDownload(download, operation)
}

function presentActiveDownload(operation: TaskOperationRead, execution?: DownloadExecution): DownloadPresentation {
    if (operation.progressMeta?.canceling === true || operation.context?.cancel_requested === true || execution?.canceling) {
        return {status: 'canceling', ...workingPresentation('Canceling', 'Stopping the download and its owned auxiliary work before cleaning up.'), canCancel: false, canRetry: false}
    }
    if (operation.status === 'QUEUED') return {status: 'pending', ...waitingPresentation('download_capacity'), canRetry: false}
    const main = execution?.stages.find(stage => stage.id === execution.main_activity)
    const media = execution?.stages.find(stage => stage.id === 'media')
    const transferPercent = execution?.phase === 'transferring' && main?.id === 'media' && media?.fraction != null
        ? Math.max(0, Math.min(100, Math.floor(media.fraction * 100))) : null
    const wait = (main?.wait || operation.progressMeta?.wait_state) as DownloadWaitState | undefined
    if (wait?.reason) return {
        status: 'waiting',
        ...waitingPresentation(wait.reason, wait.message, transferPercent, wait.until),
    }
    if (operation.status === 'WAITING') return {status: 'waiting', ...waitingPresentation('dependency', operation.message, transferPercent)}
    const secondary = execution?.stages.filter(stage => stage.id !== main?.id && ['running', 'waiting'].includes(stage.state))
        .map(stage => stage.wait ? `${activityLabel(stage)}: waiting` : activityLabel(stage)).join(' / ')
    if (execution?.phase === 'transferring' && main?.id === 'media') {
        const basis = media?.segments_total
            ? `${media.segments_done || 0}/${media.segments_total} media segments`
            : media?.total_bytes
                ? `${formatBytes(media.bytes_received)} / ${formatBytes(media.total_bytes)} downloaded`
                : `${formatBytes(media?.bytes_received ?? 0)} downloaded; total size unknown`
        if (transferPercent !== null) return {status: 'downloading', mode: 'determinate', active: true, percent: transferPercent,
            label: `${transferPercent}%`, detail: `Primary media transfer: ${basis}.`, icon: faIcon('fass', 'download'), secondary,
            canCancel: true, canRetry: true}
        return {status: 'downloading', ...workingPresentation('Downloading', basis), secondary}
    }
    const compact = main?.code.startsWith('embed') ? 'Embedding' : main?.code.startsWith('publish') ? 'Publishing'
        : execution?.phase === 'preparing' ? 'Preparing' : main ? activityLabel(main) : 'Preparing'
    const label = main?.id === 'media' && execution?.primary_transfer_complete ? 'Finishing' : main ? activityLabel(main) : 'Preparing'
    return {status: execution?.primary_transfer_complete ? 'local_processing' : 'preparing',
        ...workingPresentation(label, `${label}.`, compact), secondary}
}

function presentSettledDownload(download?: MediaDownloadDomainViewRead, operation?: TaskOperationRead): DownloadPresentation {
    if (operation?.status === 'SUCCEEDED') return terminal(operation.context?.is_redownload ? 'redownloaded' : 'downloaded', 'Downloaded', 'All required outputs were published successfully.', 'success')
    if (download?.accessLocked && download.artifactStatus !== 'available' && !operation?.status?.match(/SUCCEEDED|CANCELED/)) return lockedPresentation(download)
    if (operation?.status === 'FAILED' || operation?.status === 'PARTIAL') return failed(operation.error || operation.message || 'Download failed.', operationSignIn(operation))
    if (operation?.status === 'CANCELED') return terminal('canceled', 'Canceled', 'The download was canceled.', 'canceled')
    // The live operation list holds a limited number of operations. After a
    // bulk action queues thousands of downloads, the newest queued ones are
    // left out of it, and the server's queue position still says they wait.
    if (!operation && download?.queuePosition != null) return {status: 'pending', ...waitingPresentation('download_capacity'), canRetry: false}
    if (download?.artifactStatus === 'available') return terminal(download.latestTaskIsRedownload ? 'redownloaded' : 'downloaded', 'Downloaded', 'The media file is available.', 'success')
    if (download?.artifactStatus === 'missing') return terminal('missing', 'Missing', 'The downloaded file could not be found.', 'error')
    if (download?.artifactStatus === 'corrupted') return terminal('corrupted', 'Corrupted', download.artifactError || 'The downloaded file failed verification.', 'error')
    if (download?.latestTaskStatus === 'RUNNING') return {status: 'preparing', ...workingPresentation('Preparing', 'Waiting for the current execution snapshot.')}
    if (download?.latestTaskStatus === 'FAILED') return failed(download.latestTaskError || 'Download failed.', download.signIn ?? null)
    if (download?.automaticRetrySuppressed || download?.latestTaskStatus === 'CANCELED') return terminal('canceled', 'Canceled', 'No automatic replacement is queued.', 'canceled')
    return terminal('not_downloaded', 'Not downloaded', 'No download is currently queued.')
}
