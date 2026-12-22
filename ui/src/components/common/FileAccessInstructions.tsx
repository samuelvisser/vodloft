import {useState} from 'react'
import {Link} from 'react-router-dom'
import {useQueryClient} from '@tanstack/react-query'
import {apiFetch, responseError} from '../../lib/api'
import {can} from '../../lib/access'
import {accessSteps, deleteSteps} from '../../lib/fileAccess'
import {FILE_CHANGES_LINK, FILE_CHANGES_NAMES, FILE_CHANGES_PLACE, FILE_CHANGES_SETTING} from '../../lib/fileChanges'
import {faIcon} from '../../icons/faIcon'
import type {FileAccess, Refusal} from '../../types/schemas/file_access'
import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import ChoiceBar from './ChoiceBar'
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

type Restricted = 'allow_retention' | 'download_only'

const RESTRICTED: Record<Restricted, string[]> = {
    allow_retention: [
        'It still deletes files, such as older episodes a Download Profile no longer keeps, and replaces a file with a '
        + 'better version.',
        'It renames a file only within its folder. A new folder or new metadata only applies to new downloads: files '
        + 'that are there stay where they are, as they are.',
    ],
    download_only: [
        'It only adds new files: it never deletes, replaces, renames or changes one, and hides the settings that would.',
        'A new name, folder or metadata only applies to new downloads. A download you delete in VODLoft leaves its '
        + 'files on disk.',
        'Its caches stay inside the container, where it can clean them up.',
    ],
}

/** For a download folder where VODLoft may add files but not change them: it stops modifying files once they are
 *  downloaded, after the person read what that means and chose whether it still deletes them. */
function LeaveFilesAloneButton() {
    const queryClient = useQueryClient()
    const [open, setOpen] = useState(false)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [choice, setChoice] = useState<Restricted>('allow_retention')

    const leave = async () => {
        setBusy(true)
        setError(null)
        try {
            const response = await apiFetch('/settings/file-changes', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({fileChanges: choice}),
            })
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
                    VODLoft then never modifies a file once it is downloaded, for a download folder where it may add
                    files but not change them. It always downloads to the temporary folder first, and puts each file
                    in its folder once.
                </p>
                <p>Should VODLoft still delete files?</p>
                <ChoiceBar
                    ariaLabel="What VODLoft may still do"
                    value={choice}
                    onChange={setChoice}
                    disabled={busy}
                    options={(['allow_retention', 'download_only'] as const).map((value) => ({
                        value, label: FILE_CHANGES_NAMES[value],
                    }))}
                />
                <ul>
                    {RESTRICTED[choice].map((line) => <li key={line}>{line}</li>)}
                </ul>
                <p>
                    You can change this again at any time with {FILE_CHANGES_SETTING} in{' '}
                    <Link to={FILE_CHANGES_LINK} onClick={() => setOpen(false)}>{FILE_CHANGES_PLACE}</Link>.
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
