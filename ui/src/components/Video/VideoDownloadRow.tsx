import type {LocalMediaProfileRead} from '../../types/schemas/local_media_profile'
import type {MediaDownloadViewRead} from '../../types/schemas/media_download'
import {DownloadRow, useDownloadRowRequest} from '../MediaDownload/DownloadRow'
import {useFileChangeRules} from '../../lib/fileChanges'

/** One Video Local Media Profile and the state of this video's download for it. */
export function VideoDownloadRow({
    profile,
    download,
    downloadStateKnown = true,
    videoId,
}: {
    profile: LocalMediaProfileRead
    download?: MediaDownloadViewRead
    downloadStateKnown?: boolean
    videoId: number
}) {
    const {busy, request, cancel, retry, present, isStarting} = useDownloadRowRequest(['videoDownloads', videoId])
    // Download only replaces no file, so a finished download is not downloaded again.
    const replacesFiles = useFileChangeRules().deletes

    const startDownload = () => request(
        `/videos/${videoId}/downloads`,
        {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({localMediaProfileId: profile.id}),
        },
        'Could not start the download',
    )
    const retryDownload = (retried: MediaDownloadViewRead) => retry(
        retried,
        `/media-downloads/${retried.id}/retry`,
        {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'},
        'Could not retry the download',
    )

    const succeeded = download?.presentation.outcome === 'success'
    const starting = isStarting(download)
    return (
        <DownloadRow
            profile={profile}
            download={download && present(download)}
            downloadStateKnown={downloadStateKnown}
            busy={busy}
            starting={starting}
            retry={download && !starting && !download.presentation.active && download.presentation.canRetry
                && (replacesFiles || !succeeded)
                ? {
                    title: succeeded ? 'Re-download' : 'Retry download',
                    label: succeeded ? `Re-download ${profile.name}` : `Retry download for ${profile.name}`,
                    onClick: () => void retryDownload(download),
                }
                : null}
            onDownload={() => void startDownload()}
            onCancel={() => download && void cancel(download)}
        />
    )
}
