import {accessSteps, deleteSteps} from '../../lib/fileAccess'
import type {FileAccess, Refusal} from '../../types/schemas/file_access'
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
        <Instructions
            title="How do I give VODLoft access?"
            steps={accessSteps(access)}
            note="Once VODLoft can change the files, what Home says about them goes away within 15 minutes."
        />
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
