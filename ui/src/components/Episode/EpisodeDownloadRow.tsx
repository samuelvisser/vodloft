import {useFileChangeRules} from '../../lib/fileChanges'
import {useState} from 'react'

import {isPublicationDelayWait} from '../../lib/downloadProgress'
import type {LocalMediaProfileRead} from '../../types/schemas/local_media_profile'
import type {MediaDownloadViewRead} from '../../types/schemas/media_download'
import {faIcon} from '../../icons/faIcon'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import type {EpisodeFilter} from '../../types/schemas/download_profile'
import {filterSentence, plainText, type SentenceWords} from '../DownloadProfile/whichEpisodesText'
import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import {DownloadRow, useDownloadRowRequest} from '../MediaDownload/DownloadRow'
import {collectionWords} from '../../lib/collectionWords'
import {
    ImmediateSafeDelayConfirmDialog,
    SafeDelayConfirmDialog,
    freezeSafeDelaySchedulePreference,
    shouldPromptForSafeDelay,
} from './SafeDelayDownloadDialogs'

/** What happens to a download later, such as "Checks for a better version on Nov 10". */
function upgradeText(download: MediaDownloadViewRead): string | null {
    // A download of the countdown version is replaced once the countdown is gone; the upgrade check waits for that.
    if (download.redownloadWhenFinal && download.presentation.outcome === 'success') {
        return 'Re-downloads once the countdown is removed'
    }
    if (download.upgradeResult === 'upgraded') return 'Upgraded to a better version'
    // A kept download stays as it is: the upgrade check leaves it alone until it is no longer kept.
    if (download.upgradeCheckAt && !download.kept) {
        const day = download.upgradeCheckAt.toLocaleDateString(undefined, {month: 'short', day: 'numeric'})
        return `${download.upgradeCheckAt.getTime() > Date.now() ? 'Checks' : 'Checked'} for a better version on ${day}`
    }
    if (download.upgradeResult === 'checked') return 'Checked: no better version'
    return null
}

type SafeDelayAction = 'download' | 'retry'
type SafeDelayDialogState = {
    action: SafeDelayAction
    step: 'choice' | 'immediate'
}

export function EpisodeDownloadRow({
    profile,
    download,
    downloadStateKnown = true,
    episodeSlug,
    confirmCountdownDownload,
    confirmSafeDelayDownload,
    safeDelayReadyAt,
    skippedBy,
    waitsForCountdown = false,
    words,
    goneReason,
}: {
    profile: LocalMediaProfileRead
    download?: MediaDownloadViewRead
    downloadStateKnown?: boolean
    episodeSlug: string
    confirmCountdownDownload: boolean
    confirmSafeDelayDownload: boolean
    safeDelayReadyAt: Date | null
    /** The Which episodes filter that keeps this episode from downloading automatically. */
    skippedBy?: EpisodeFilter
    /** Whether its Download Profile downloads this episode by itself once the countdown is gone. */
    waitsForCountdown?: boolean
    /** What the collection calls its seasons and episodes: albums and tracks in a Music collection. */
    words?: SentenceWords
    /** Why the episode can't be downloaded (again), such as its Site's retention having removed it. */
    goneReason?: string
}) {
    const {busy, request, cancel, retry, present, isStarting} = useDownloadRowRequest(['episodeDownloads', episodeSlug])
    // Download only replaces no file, so a finished download is not downloaded again.
    const replacesFiles = useFileChangeRules().deletes
    const starting = isStarting(download)
    const [countdownConfirm, setCountdownConfirm] = useState(false)
    const episode = (words ?? collectionWords(null)).episode
    const [safeDelayDialog, setSafeDelayDialog] = useState<SafeDelayDialogState | null>(null)
    const [safeDelaySchedulePreferred, setSafeDelaySchedulePreferred] = useState<boolean | null>(null)
    const [safeDelaySubmitting, setSafeDelaySubmitting] = useState<'schedule' | 'immediate' | null>(null)
    const [redownloadWhenFinal, setRedownloadWhenFinal] = useState(true)
    const [redownloadWhenDelayPassed, setRedownloadWhenDelayPassed] = useState(true)

    const publicationDelayWait = Boolean(
        download
        && isPublicationDelayWait(download.operation)
    )
    const schedulePreferred = safeDelaySchedulePreferred === true
    const safeDelayIsRetry = safeDelayDialog?.action === 'retry'

    const startDownload = ({
        redownloadFinal = false,
        redownloadDelayPassed = false,
        scheduleForDelay = false,
    }: {
        redownloadFinal?: boolean
        redownloadDelayPassed?: boolean
        scheduleForDelay?: boolean
    } = {}) =>
        request(
            `/episodes/${encodeURIComponent(episodeSlug)}/downloads`,
            {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    localMediaProfileId: profile.id,
                    redownloadWhenFinal: redownloadFinal,
                    redownloadWhenDelayPassed: redownloadDelayPassed,
                    scheduleForDelay,
                }),
            },
            scheduleForDelay ? 'Could not schedule the download' : 'Could not start the download',
        )

    const retryDownload = ({
        redownloadDelayPassed = false,
        scheduleForDelay = false,
    }: {
        redownloadDelayPassed?: boolean
        scheduleForDelay?: boolean
    } = {}) => {
        const path = `/media-downloads/${download!.id}/retry`
        const init = {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                redownloadWhenDelayPassed: redownloadDelayPassed,
                scheduleForDelay,
            }),
        }
        // A scheduled re-download only waits for the safety delay, so there is nothing to show as starting.
        return scheduleForDelay
            ? request(path, init, 'Could not schedule the re-download')
            : retry(download!, path, init, 'Could not retry the download')
    }

    const closeSafeDelayDialogs = () => {
        setSafeDelayDialog(null)
    }

    const openSafeDelayDialog = (action: SafeDelayAction) => {
        // Freeze the primary action for this mounted row. Unrelated re-renders
        // must not swap buttons under the user as the ten-minute threshold passes.
        // A page reload remounts the row and recalculates the preference.
        setSafeDelaySchedulePreferred((current) => (
            freezeSafeDelaySchedulePreference(current, safeDelayReadyAt)
        ))
        setSafeDelayDialog({action, step: 'choice'})
    }

    const requestDownload = () => {
        if (confirmCountdownDownload) {
            setRedownloadWhenFinal(true)
            setCountdownConfirm(true)
            return
        }
        if (shouldPromptForSafeDelay(confirmSafeDelayDownload, safeDelayReadyAt)) {
            setRedownloadWhenDelayPassed(true)
            openSafeDelayDialog('download')
            return
        }
        void startDownload()
    }

    const requestRetry = () => {
        if (shouldPromptForSafeDelay(confirmSafeDelayDownload, safeDelayReadyAt)) {
            setRedownloadWhenDelayPassed(true)
            openSafeDelayDialog('retry')
            return
        }
        void retryDownload()
    }

    const scheduleSafeDelayDownload = async () => {
        setSafeDelaySubmitting('schedule')
        try {
            if (safeDelayDialog?.action === 'retry') {
                await retryDownload({scheduleForDelay: true})
            } else {
                await startDownload({scheduleForDelay: true})
            }
            closeSafeDelayDialogs()
        } finally {
            setSafeDelaySubmitting(null)
        }
    }

    const downloadImmediately = async () => {
        setSafeDelaySubmitting('immediate')
        try {
            if (safeDelayDialog?.action === 'retry') {
                await retryDownload({redownloadDelayPassed: redownloadWhenDelayPassed})
            } else {
                await startDownload({redownloadDelayPassed: redownloadWhenDelayPassed})
            }
            closeSafeDelayDialogs()
        } finally {
            setSafeDelaySubmitting(null)
        }
    }

    const requestImmediateSafeDelayDownload = () => {
        if (!schedulePreferred) {
            void downloadImmediately()
            return
        }
        setRedownloadWhenDelayPassed(true)
        setSafeDelayDialog((current) => (
            current ? {...current, step: 'immediate'} : current
        ))
    }

    const showRetryButton = Boolean(
        download
        && !starting
        && (
            (!download.presentation.active && download.presentation.canRetry
                && (replacesFiles || download.presentation.outcome !== 'success'))
            || publicationDelayWait
        )
    )

    const succeeded = download?.presentation.outcome === 'success'
    const kept = !!download?.kept
    // Keep matters once a download exists; retention never deletes a kept download.
    const keepButton = download && download.type === 'episode' ? (
        <button
            type="button"
            className={`icon-btn${kept ? ' is-active' : ''}`}
            disabled={busy}
            aria-pressed={kept}
            title={kept ? 'Kept: never deleted by the date window. Click to stop keeping it' : 'Keep: never delete this download automatically'}
            aria-label={kept ? `Stop keeping ${profile.name}` : `Keep ${profile.name}`}
            onClick={() => void request(
                `/media-downloads/${download.id}/kept`,
                {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({kept: !kept})},
                'Could not change Keep',
            )}
        >
            <FontAwesomeIcon icon={faIcon('fass', 'thumbtack')}/>
        </button>
    ) : null
    const skippedNote = skippedBy && !download ? (
        <span title="Which episodes on its Download Profile">Skipped by filter: {plainText(filterSentence(skippedBy, undefined, undefined, undefined, undefined, words)).replace(/^\w/, (c) => c.toLowerCase())}</span>
    ) : waitsForCountdown && !download ? (
        <span title="Its Download Profile does not download episodes that still contain the countdown">Waiting for the countdown to be removed</span>
    ) : kept ? <span>Marked to never be deleted automatically</span> : null
    const upgrade = download && upgradeText(download)
    const note = skippedNote || upgrade
        ? <>{skippedNote}{skippedNote && upgrade && ' · '}{upgrade}</>
        : null
    return (
        <DownloadRow
            profile={profile}
            download={download && present(download)}
            downloadStateKnown={downloadStateKnown}
            busy={busy}
            starting={starting}
            retry={showRetryButton
                ? {
                    title: publicationDelayWait ? 'Download now' : succeeded ? 'Re-download' : 'Retry download',
                    label: publicationDelayWait
                        ? `Download ${profile.name} now`
                        : succeeded
                            ? `Re-download ${profile.name}`
                            : `Retry download for ${profile.name}`,
                    onClick: requestRetry,
                    disabledReason: goneReason,
                }
                : null}
            onDownload={requestDownload}
            downloadDisabledReason={goneReason}
            onCancel={() => download && void cancel(download)}
            note={note}
            downloadLabel={(skippedBy || waitsForCountdown) && !download ? 'Download anyway' : 'Download'}
            actions={keepButton}
        >
            <ConfirmDialog
                open={countdownConfirm}
                title={`Download ${episode.singular} with countdown?`}
                onDismiss={() => {
                    if (!busy) setCountdownConfirm(false)
                }}
                icon={faIcon('fass', 'circle-exclamation')}
                dismissOnOverlayClick={!busy}
                cancelButton={{disabled: busy}}
                confirmButton={{
                    label: busy ? 'Starting…' : 'Yes, download',
                    onClick: async () => {
                        await startDownload({redownloadFinal: redownloadWhenFinal})
                        setCountdownConfirm(false)
                    },
                    icon: faIcon('fass', 'download'),
                    disabled: busy,
                }}
            >
                <p>
                    This {episode.singular} is published, but its current media still contains the countdown shown while it was live.
                </p>
                <p>
                    If you continue, VODLoft will download the current media as-is, including that countdown.
                </p>
                <label className="confirm-dialog-option">
                    <input
                        type="checkbox"
                        checked={redownloadWhenFinal}
                        onChange={(event) => setRedownloadWhenFinal(event.target.checked)}
                        disabled={busy}
                    />
                    <span>Re-download automatically when the countdown is gone</span>
                </label>
            </ConfirmDialog>
            <SafeDelayConfirmDialog
                episode={episode}
                open={safeDelayDialog?.step === 'choice'}
                isRetry={safeDelayIsRetry}
                safeDelayReadyAt={safeDelayReadyAt}
                schedulePreferred={schedulePreferred}
                busy={busy}
                submitting={safeDelaySubmitting}
                redownloadWhenDelayPassed={redownloadWhenDelayPassed}
                onRedownloadWhenDelayPassedChange={setRedownloadWhenDelayPassed}
                onDismiss={() => {
                    if (!busy) closeSafeDelayDialogs()
                }}
                onSchedule={scheduleSafeDelayDownload}
                onImmediate={requestImmediateSafeDelayDownload}
            />
            <ImmediateSafeDelayConfirmDialog
                episode={episode}
                open={safeDelayDialog?.step === 'immediate'}
                isRetry={safeDelayIsRetry}
                busy={busy}
                submitting={safeDelaySubmitting}
                redownloadWhenDelayPassed={redownloadWhenDelayPassed}
                onRedownloadWhenDelayPassedChange={setRedownloadWhenDelayPassed}
                onDismiss={() => {
                    if (!busy) closeSafeDelayDialogs()
                }}
                onImmediate={downloadImmediately}
            />
        </DownloadRow>
    )
}
