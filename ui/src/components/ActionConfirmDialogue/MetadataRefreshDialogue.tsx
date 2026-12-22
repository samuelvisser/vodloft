import {useEffect, useState, type ReactNode} from 'react'

import type {FrontendOperationDefinition} from '../../lib/operationDefinitions'
import {faIcon} from '../../icons/faIcon'
import ActionConfirmDialogue, {type ActionConfirmDialogueLocalMediaProfile} from './ActionConfirmDialogue'
import RedownloadSwitch from './RedownloadSwitch'
import {useLeavesFilesAlone} from '../../lib/leftFiles'

type MetadataRefreshDialogueProps = {
    open: boolean
    operationDefinition: FrontendOperationDefinition
    requestPath: string
    resourceLabel: string
    title: ReactNode
    /** What is looked up again, or, when nothing is, that only the files are brought up to date. */
    children: ReactNode
    onDismiss: () => void
    onStartingChange?: (starting: boolean) => void
    disabled?: boolean
    /** Whether VODLoft looks the info up at the Site again. Without, the dialogue only writes into the files. */
    refreshes: boolean
    /** The Local Media Profiles that have downloaded files here, whose files can get the new metadata. */
    localMediaProfiles: readonly ActionConfirmDialogueLocalMediaProfile[]
}

/** Refresh info of an episode or a collection, which also writes what VODLoft knows then into the downloaded files,
 * unless the user switches that off. */
export default function MetadataRefreshDialogue({
    open,
    operationDefinition,
    requestPath,
    resourceLabel,
    title,
    children,
    onDismiss,
    onStartingChange,
    disabled,
    refreshes,
    localMediaProfiles,
}: MetadataRefreshDialogueProps) {
    const [writeFiles, setWriteFiles] = useState(true)
    useEffect(() => {
        if (open) setWriteFiles(true)
    }, [open])
    // Where VODLoft leaves downloaded files as they are, only VODLoft itself is updated.
    const leavesFilesAlone = useLeavesFilesAlone()
    const hasFiles = !leavesFilesAlone && localMediaProfiles.length > 0
    // Without a lookup there is only the files to write.
    const writes = hasFiles && (writeFiles || !refreshes)
    return (
        <ActionConfirmDialogue
            open={open}
            operationDefinition={operationDefinition}
            onStartingChange={onStartingChange}
            requestPath={requestPath}
            resourceLabel={resourceLabel}
            title={title}
            onDismiss={onDismiss}
            icon={faIcon('fass', refreshes ? 'arrows-rotate' : 'file-lines')}
            confirmLabel={refreshes ? 'Refresh info' : 'Write metadata'}
            disabled={disabled || (!refreshes && !hasFiles)}
            scope_by_local_media_profile={writes}
            localMediaProfiles={localMediaProfiles}
            extraBody={{writeFiles: writes}}
        >
            {children}
            {refreshes && hasFiles && (
                <RedownloadSwitch
                    label="Write new metadata into files"
                    checked={writeFiles}
                    onChange={setWriteFiles}
                    help={writeFiles
                        ? 'Afterwards, the downloaded files get what VODLoft knows then, as their Local Media Profile '
                            + 'keeps it: tags, NFO, artwork and chapters. What the profile no longer asks for is removed.'
                        : 'Only VODLoft itself is updated: the downloaded files keep what they have.'}
                />
            )}
            {writes && (
                <p className="help">
                    Nothing is downloaded again: a file that changes is copied once with its new details, so this needs
                    free space for the largest file.
                </p>
            )}
        </ActionConfirmDialogue>
    )
}
