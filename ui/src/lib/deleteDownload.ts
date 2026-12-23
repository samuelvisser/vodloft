import type {QueryClient} from '@tanstack/react-query'
import type {Refusal} from '../types/schemas/file_access'
import {getErrorMessageFromResponse} from '../utils/helpers'
import {getAccess, can} from './access'
import {apiUrl} from './api'

/** Whether this person may delete a download with its files. */
export function mayDeleteDownloads(): boolean {
    return can('managed_downloads', 'manage') && !!getAccess()?.deleteFiles
}

/** Deletes a download with its history and files. Returns why it was refused, or null once it is gone. */
export async function deleteDownload(qc: QueryClient, id: number): Promise<Refusal | null> {
    let response: Response
    try {
        response = await fetch(`${apiUrl()}/media-downloads/${id}/files`, {method: 'DELETE', credentials: 'include'})
    } catch {
        return {error: 'Could not delete the download'}
    }
    if (!response.ok) {
        const {error, access} = await getErrorMessageFromResponse(response)
        return {error: error || 'Could not delete the download', access}
    }
    qc.removeQueries({queryKey: ['mediaDownloadHistory', id], exact: true})
    // A download is shown in multiple places, not just the Downloads page.
    for (const queryKey of [
        ['mediaDownloads'],
        ['mediaDownloadsView'],
        ['episodeDownloads'],
        ['collectionDownloads'],
        ['movieDownloads'],
        ['videoDownloads'],
        ['movies'],
        ['localMediaProfiles'],
    ]) {
        void qc.invalidateQueries({queryKey})
    }
    return null
}
