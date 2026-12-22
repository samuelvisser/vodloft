import {useState} from 'react'
import {Link} from 'react-router-dom'
import {useQueryClient} from '@tanstack/react-query'
import {apiFetch, responseError} from '../../lib/api'
import {can} from '../../lib/access'
import {accessSteps, deleteSteps} from '../../lib/fileAccess'
import {CHANGE_FILES_LINK, CHANGE_FILES_PLACE, CHANGE_FILES_SETTING} from '../../lib/leftFiles'
import {faIcon} from '../../icons/faIcon'
import type {FileAccess, Refusal} from '../../types/schemas/file_access'
import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import Instructions from './Instructions'

/** What the user can do about files VODLoft may not change, such as adopted ones that belong to another user: give it
 *  access, or delete them when that is what they wanted, after which ``onDelete`` finishes it in VODLoft. */
export function FileAccessInstructions({access, onDelete}: {access: FileAccess, onDelete?: () => Promise<unknown>}) {
    if (access.deletes) {
        return (
            <Instructions
                title={`How do I delete ${access.paths.length + access.bundles.length === 1 ? 'it' : 'them'} myself?`}
                steps={deleteSteps(access, onDelete)}
            />
        )
    }
    return (
        <>
            <Instructions
                title="How do I give VODLoft access?"
                steps={accessSteps(access)}
                note="Once VODLoft can change the files, what Home says about them goes away within 15 minutes."
            />
            {can('settings', 'manage') && <LeaveFilesAloneButton/>}
        </>
    )
}

/** For a download folder where VODLoft may add files but not change them: it stops changing files once they are
 *  downloaded, after the person read what that means. */
function LeaveFilesAloneButton() {
    const queryClient = useQueryClient()
    const [open, setOpen] = useState(false)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState<string | null>(null)

    const leave = async () => {
        setBusy(true)
        setError(null)
        try {
            const response = await apiFetch('/settings/leave-downloaded-files', {method: 'POST'})
            if (!response.ok) throw await responseError(response)
            await Promise.all([
                queryClient.invalidateQueries({queryKey: ['libraryDefaults']}),
                queryClient.invalidateQueries({queryKey: ['settings']}),
                queryClient.invalidateQueries({queryKey: ['attention']}),
            ])
            setOpen(false)
        } catch (failure) {
            setError(failure instanceof Error ? failure.message : String(failure))
        } finally {
            setBusy(false)
        }
    }

    return (
        <>
            <button type="button" className="btn btn-secondary file-access-leave" onClick={() => setOpen(true)}>
                Don't give VODLoft access
            </button>
            <ConfirmDialog
                open={open}
                title="Leave downloaded files as they are?"
                icon={faIcon('fass', 'lock')}
                onDismiss={() => setOpen(false)}
                dismissOnOverlayClick={!busy}
                cancelButton={{disabled: busy}}
                confirmButton={{
                    label: busy ? 'Saving…' : 'Leave files as they are', onClick: leave, disabled: busy,
                    className: 'btn btn-primary',
                }}
            >
                <p>
                    VODLoft then never changes a file once it is downloaded, for a download folder where it may add
                    files but not change them:
                </p>
                <ul>
                    <li>It always downloads to the temporary folder first, and puts each file in its folder once.</li>
                    <li>
                        A new name, folder or metadata only applies to new downloads. Files that are there keep theirs,
                        and nothing is downloaded again over them.
                    </li>
                    <li>Where it would delete a file, it shows you how to delete it yourself.</li>
                </ul>
                <p>
                    You can change this again at any time with {CHANGE_FILES_SETTING} in{' '}
                    <Link to={CHANGE_FILES_LINK} onClick={() => setOpen(false)}>{CHANGE_FILES_PLACE}</Link>.
                </p>
                {error && <p className="error" role="alert">{error}</p>}
            </ConfirmDialog>
        </>
    )
}

/** Why something the user started was refused, with the steps that help. */
export function RefusedError({error, access, onDelete}: Refusal & {onDelete?: () => Promise<unknown>}) {
    return (
        <div className="refused-error" role="alert">
            <p className="form-error">{error}</p>
            {access && <FileAccessInstructions access={access} onDelete={onDelete}/>}
        </div>
    )
}
