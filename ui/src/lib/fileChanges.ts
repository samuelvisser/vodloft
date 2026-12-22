import {createSelectRegistry} from '../utils/selectRegistry'
import {useLibraryDefaults} from './settings'

export type FileChanges = 'download_only' | 'allow_retention' | 'modify_files'

/** Where the setting is, in the words the Settings page uses. */
export const FILE_CHANGES_SETTING = 'Downloaded files'
export const FILE_CHANGES_PLACE = 'Settings › Downloads › Storage and filenames'
export const FILE_CHANGES_LINK = '/settings?tab=downloads'

/** Each mode's name, everywhere it is shown. */
export const FileChangesReg = createSelectRegistry('FileChanges', {
    download_only: {label: 'Download only'},
    allow_retention: {label: 'Allow retention'},
    modify_files: {label: 'Modify files'},
} satisfies Record<FileChanges, {label: string}>)

/** What VODLoft may do to downloaded files in each mode, as the backend's ``FileChanges`` answers it. Code asks one
 *  of these questions, never which mode it is. */
export type FileChangeRules = {
    /** May delete a downloaded file, and replace one with a better version of it. */
    deletes: boolean
    /** May give a downloaded file a new name within its folder. */
    renames: boolean
    /** May move a downloaded file to another folder, and remove the folders that leaves empty. */
    moves: boolean
    /** May write into a downloaded file: its tags, NFO, artwork and chapters. */
    rewrites: boolean
}

export function fileChangeRules(mode: FileChanges): FileChangeRules {
    return {
        deletes: mode !== 'download_only',
        renames: mode !== 'download_only',
        moves: mode === 'modify_files',
        rewrites: mode === 'modify_files',
    }
}

/** Why something that writes into downloaded files may not be picked while VODLoft does not write into them. */
export const NOT_MODIFIED_REASON = `VODLoft doesn't modify downloaded files, so this is off. Set ${FILE_CHANGES_SETTING} `
    + `to ${FileChangesReg.getLabel('modify_files')} in ${FILE_CHANGES_PLACE} to use it.`

/** Why something that moves downloaded files to another folder may not be picked while VODLoft does not move them. */
export const NOT_MOVED_REASON = `VODLoft doesn't move downloaded files to another folder, so this is off. Set `
    + `${FILE_CHANGES_SETTING} to ${FileChangesReg.getLabel('modify_files')} in ${FILE_CHANGES_PLACE} to use it.`

/** Why something that deletes, replaces or renames downloaded files may not be picked in Download only. */
export const DOWNLOAD_ONLY_REASON = `VODLoft only downloads new files, so this is off. Set ${FILE_CHANGES_SETTING} to `
    + `${FileChangesReg.getLabel('allow_retention')} or ${FileChangesReg.getLabel('modify_files')} in ${FILE_CHANGES_PLACE} to use it.`

/** What VODLoft may do to downloaded files now. Everything while that is not known yet, as it is by default. */
export function useFileChangeRules(): FileChangeRules {
    return fileChangeRules(useLibraryDefaults().data?.fileChanges ?? 'modify_files')
}
