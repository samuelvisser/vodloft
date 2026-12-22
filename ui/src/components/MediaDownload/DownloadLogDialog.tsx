import {useState} from 'react'
import {useQueryClient} from '@tanstack/react-query'
import toast from '../../lib/toast'
import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import Modal from '../Modal/Modal'
import {getErrorMessageFromResponse} from '../../utils/helpers'
import DownloadStageTimings from '../DownloadProgress/DownloadStageTimings'
import DownloadProgressStatus from '../DownloadProgress/DownloadProgressStatus'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {useMediaDownloadHistory} from '../../lib/mediaDownloadHistory'
import {MediaDownloadStatusReg} from '../../types/media_download'
import {PUBLISH_STATUS_LABELS} from '../../types/episode'
import {MediaDownloadViewRead} from '../../types/schemas/media_download'
import {movieExtraTypeLabel} from '../../utils/movieExtras'
import type {Refusal} from '../../types/schemas/file_access'
import {RefusedError} from '../common/FileAccessInstructions'
import {faIcon} from '../../icons/faIcon'
import {apiUrl} from '../../lib/api'
import {deleteDownload} from '../../lib/deleteDownload'
import {useFileChangeRules} from '../../lib/fileChanges'
import FilesStayNote from '../common/FilesStayNote'

type Props = {
    row: MediaDownloadViewRead | null
    onClose: () => void
}

function formatDateTime(value: string | null | undefined): string {
    if (!value) return '—'
    try {
        const normalized = /(?:Z|[+-]\d\d:\d\d)$/i.test(value) ? value : `${value}Z`
        return new Date(normalized).toLocaleString()
    } catch {
        return String(value)
    }
}

function attemptLabel(isRedownload: boolean | null | undefined): string | null {
    if (isRedownload === true) return 'Redownload'
    if (isRedownload === false) return 'Initial download'
    return null
}

function mediaTypeLabel(type: string, movieExtraType?: string | null): string {
    if (type === 'movie') return 'Movie'
    if (type === 'movie_extra') return movieExtraTypeLabel(movieExtraType)
    if (type === 'episode') return 'Episode'
    return type ? type.replace(/_/g, ' ').replace(/^./, (char) => char.toUpperCase()) : 'Media'
}

function mediaTitle(row: MediaDownloadViewRead): string {
    return row.mediaTitle ?? row.movieTitle ?? row.episodeTitle ?? 'Download log'
}

/** Full detail view for one download row: current state plus durable action history. */
export default function DownloadLogDialog({row, onClose}: Props) {
    const history = useMediaDownloadHistory(row?.id)
    const qc = useQueryClient()
    const [confirmDelete, setConfirmDelete] = useState(false)
    // Where VODLoft may not delete files (Download only), deleting a download only forgets it.
    const deletesFiles = useFileChangeRules().deletes
    const [deleteBusy, setDeleteBusy] = useState(false)
    const [deleteError, setDeleteError] = useState<Refusal | null>(null)
    const [checkBusy, setCheckBusy] = useState(false)

    // Locked media: the user may have gained access, or the video may be open for everyone now.
    const checkAgain = async () => {
        if (!row || checkBusy) return
        setCheckBusy(true)
        try {
            const response = await fetch(`${apiUrl()}/media-downloads/${row.id}/check-access`, {
                method: 'POST',
                credentials: 'include',
            })
            if (!response.ok) {
                const {error} = await getErrorMessageFromResponse(response)
                toast.error(error || 'Could not check the download again')
                return
            }
            toast.success('VODLoft checks it again and downloads it when it can')
            void qc.invalidateQueries({queryKey: ['mediaDownloadHistory', row.id]})
            for (const queryKey of [['mediaDownloads'], ['mediaDownloadsView'], ['episodeDownloads'], ['videoDownloads']]) {
                void qc.invalidateQueries({queryKey})
            }
        } catch {
            toast.error('Could not check the download again')
        } finally {
            setCheckBusy(false)
        }
    }

    const onDelete = async () => {
        if (!row || deleteBusy) return
        setDeleteBusy(true)
        // It stays in the dialog, where the steps that help can be followed before trying again.
        const refusal = await deleteDownload(qc, row.id)
        setDeleteBusy(false)
        setDeleteError(refusal)
        if (refusal) return
        setConfirmDelete(false)
        onClose()
        toast.success(deletesFiles ? 'Download, history and files deleted' : 'Download and history deleted')
    }

    if (!row) return null

    const entries = history.data?.pages.flatMap((page) => page.items) ?? []
    const currentAttempt = attemptLabel(row.isRedownloadAttempt)
    const downloadedVersion = row.downloadedPublishStatus
        ? PUBLISH_STATUS_LABELS[row.downloadedPublishStatus] ?? row.downloadedPublishStatus
        : null

    return (
        <>
            <Modal
                onDismiss={() => {
                    if (!deleteBusy && !confirmDelete) onClose()
                }}
                className="modal modal-wide download-log-dialog"
                labelledBy="download-log-title"
            >
                <div className="modal-header">
                    <div className="modal-icon" aria-hidden>
                        <FontAwesomeIcon icon={faIcon('fass', 'file-lines')}/>
                    </div>
                    <h2 id="download-log-title" className="modal-title">
                        {mediaTitle(row)}
                    </h2>
                </div>

                <dl className="log-meta">
                    <div><dt>Media type</dt><dd>{mediaTypeLabel(String(row.type), row.movieExtraType)}</dd></div>
                    {row.type === 'movie_extra' && <div><dt>Movie</dt><dd>{row.movieTitle ?? '—'}</dd></div>}
                    {row.type === 'episode' && <div><dt>Collection</dt><dd>{row.collectionTitle ?? '—'}</dd></div>}
                    <div><dt>Profile</dt><dd>{row.localMediaProfileName ?? '—'}</dd></div>
                    <div>
                        <dt>Current status</dt>
                        <dd>
                            <DownloadProgressStatus presentation={row.presentation}/>
                        </dd>
                    </div>
                    {currentAttempt && <div><dt>Current attempt</dt><dd>{currentAttempt}</dd></div>}
                    {downloadedVersion && <div><dt>Version downloaded</dt><dd>{downloadedVersion}</dd></div>}
                </dl>

                <div className="log-history-scroll">
                    <dl className="log-meta log-file-meta">
                        <div><dt>File</dt><dd className={row.filePath ? 'mono' : undefined}>{row.filePath || '—'}</dd></div>
                    </dl>

                    <p className="modal-text log-section-label">Download history</p>
                    {history.isLoading ? (
                        <p className="modal-text">Loading…</p>
                    ) : history.isError ? (
                        <p className="modal-text">Could not load download history.</p>
                    ) : entries.length === 0 ? (
                        <p className="modal-text">No history recorded yet.</p>
                    ) : (
                        <div className="log-attempts">
                            {entries.map((entry) => (
                                <div key={entry.id} className="log-attempt">
                                    <div className="log-attempt-header">
                                        <span className={`log-attempt-status log-attempt-status-${entry.status}`}>
                                            {MediaDownloadStatusReg.getLabelLoose(entry.status)}
                                        </span>
                                        <span className="log-attempt-type">{entry.label}</span>
                                        <span className="log-attempt-time">
                                            {formatDateTime(entry.occurredAt)}
                                        </span>
                                    </div>
                                    <DownloadStageTimings value={entry.metadata.lifecycle}/>
                                    {(entry.duration || entry.detail) && (
                                        <div className="log-attempt-details">
                                            {entry.duration && <span>Duration: {entry.duration}</span>}
                                            {entry.detail && <span>{entry.detail}</span>}
                                        </div>
                                    )}
                                </div>
                            ))}
                        </div>
                    )}

                    {history.hasNextPage && (
                        <div className="modal-actions log-history-actions">
                            <button
                                type="button"
                                className="btn"
                                disabled={history.isFetchingNextPage}
                                onClick={() => void history.fetchNextPage()}
                            >
                                {history.isFetchingNextPage ? 'Loading…' : 'Load older history'}
                            </button>
                        </div>
                    )}
                </div>

                <div className="modal-actions log-dialog-actions">
                    <button
                        type="button"
                        className="btn btn-danger log-dialog-delete"
                        disabled={deleteBusy}
                        onClick={() => {
                            setDeleteError(null)
                            setConfirmDelete(true)
                        }}
                    >
                        Delete download
                    </button>
                    {row.accessLocked && row.accessRefusedAt && (
                        <button
                            type="button"
                            className="btn"
                            disabled={checkBusy || deleteBusy}
                            onClick={() => void checkAgain()}
                            title="Gained access? VODLoft tries to download it once more."
                        >
                            <FontAwesomeIcon icon={faIcon('fass', checkBusy ? 'spinner' : 'unlock')} spin={checkBusy} aria-hidden/>
                            {' '}Check again
                        </button>
                    )}
                    <button type="button" className="btn" disabled={deleteBusy} onClick={onClose}>Close</button>
                </div>
            </Modal>
            <ConfirmDialog
                open={confirmDelete}
                title={deletesFiles ? 'Delete download and files?' : 'Delete download?'}
                onDismiss={() => {
                    if (!deleteBusy) setConfirmDelete(false)
                }}
                icon={faIcon('fass', 'trash')}
                iconTone="danger"
                confirmButton={{
                    label: deleteBusy ? 'Deleting…' : 'Delete download',
                    onClick: onDelete,
                    className: 'btn btn-danger',
                    disabled: deleteBusy,
                    icon: deleteBusy ? faIcon('fass', 'spinner') : undefined,
                    iconSpin: deleteBusy,
                }}
                cancelButton={{disabled: deleteBusy}}
                dismissOnOverlayClick={!deleteBusy}
            >
                <p>
                    Permanently delete the download for &quot;{mediaTitle(row)}&quot;?
                    {deletesFiles ? (
                        ' This will stop any active download and remove its record, download history, media file and '
                        + 'associated downloaded files from the filesystem.'
                    ) : ' This will stop any active download and remove its record and download history.'}
                </p>
                {!deletesFiles && <FilesStayNote/>}
                {row.removedBy && deletesFiles ? (
                    <p className="confirm-dialog-warning" role="alert">
                        <FontAwesomeIcon icon={faIcon('fass', 'triangle-exclamation')} aria-hidden="true"/>
                        <span>This expired on {row.removedBy.siteName}, which removes its media after a while.
                        Once you delete this download, VODLoft can&apos;t download it again, so it is gone for good.</span>
                    </p>
                ) : null}
                <p>
                    This action cannot be undone.
                    {row.removedBy ? '' : deletesFiles
                        ? ' A Download Profile that covers this episode may download it again.'
                        : ' A Download Profile that covers this episode may download it again, as a second file next to this one.'}
                </p>
                {deleteError && <RefusedError {...deleteError} onDelete={onDelete}/>}
            </ConfirmDialog>
        </>
    )
}
