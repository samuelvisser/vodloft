import {useLibraryDefaults} from './settings'

export type FileChanges = 'download_only' | 'allow_retention' | 'modify_files'

/** Where the setting is, in the words the Settings page uses. */
export const FILE_CHANGES_SETTING = 'Downloaded files'
export const FILE_CHANGES_PLACE = 'Settings › Downloads › Storage and filenames'
export const FILE_CHANGES_LINK = '/settings?tab=downloads'

export const FILE_CHANGES_NAMES: Record<FileChanges, string> = {
    download_only: 'Download only',
    allow_retention: 'Allow retention',
    modify_files: 'Modify files',
}

/** Why something that modifies downloaded files may not be picked while VODLoft does not modify them. */
export const NOT_MODIFIED_REASON = `VODLoft doesn't modify downloaded files, so this is off. Set ${FILE_CHANGES_SETTING} `
    + `to ${FILE_CHANGES_NAMES.modify_files} in ${FILE_CHANGES_PLACE} to use it.`

/** Why something that deletes or replaces downloaded files may not be picked in Download only. */
export const DOWNLOAD_ONLY_REASON = `VODLoft only downloads new files, so this is off. Set ${FILE_CHANGES_SETTING} to `
    + `${FILE_CHANGES_NAMES.allow_retention} or ${FILE_CHANGES_NAMES.modify_files} in ${FILE_CHANGES_PLACE} to use it.`

/** What VODLoft may do to a file once it is downloaded; undefined while that is not known yet. */
export function useFileChanges(): FileChanges | undefined {
    return useLibraryDefaults().data?.fileChanges
}

/** Whether VODLoft may move downloaded files to another folder and rewrite them. True while that is not known yet. */
export function useModifiesFiles(): boolean {
    const changes = useFileChanges()
    return changes === undefined || changes === 'modify_files'
}

/** Whether VODLoft may delete downloaded files, replace them with a better version and rename them within their
 *  folder: all but Download only. True while that is not known yet. */
export function useDeletesFiles(): boolean {
    return useFileChanges() !== 'download_only'
}
