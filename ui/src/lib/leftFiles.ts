import {useLibraryDefaults} from './settings'

/** Where the setting is, in the words the Settings page uses. */
export const CHANGE_FILES_SETTING = 'Change downloaded files'
export const CHANGE_FILES_PLACE = 'Settings › Downloads › Storage and filenames'
export const CHANGE_FILES_LINK = '/settings?tab=downloads'

/** Why something that changes downloaded files may not be picked while VODLoft leaves them alone. */
export const LEFT_ALONE_REASON = `VODLoft doesn't change downloaded files, so this is off. Turn on ${CHANGE_FILES_SETTING} in `
    + `${CHANGE_FILES_PLACE} to use it.`

/** Whether VODLoft leaves files as they are once they are downloaded: it then never renames, moves, rewrites or
 *  deletes one, and shows how to delete a file instead. False while that is not known yet. */
export function useLeavesFilesAlone(): boolean {
    return useLibraryDefaults().data?.changeDownloadedFiles === false
}
