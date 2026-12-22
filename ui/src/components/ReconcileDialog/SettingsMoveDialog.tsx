import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import MoveCauses from '../common/ChangePreview/MoveCauses'
import EffectSteps from '../common/ChangePreview/EffectSteps'
import {Steps} from '../common/ChangePreview/ChangeSteps'
import {faIcon} from '../../icons/faIcon'
import {useFileChangeRules} from '../../lib/fileChanges'
import type {EffectWords} from '../common/ChangePreview/EffectSteps'
import type {ChangePreview} from '../../types/schemas/change_preview'

type Props = {
    open: boolean
    /** What moves, such as "the episodes of Northwind Workshop". */
    what: string
    /** The collection whose settings change; none when they are a creator's, of all their collections. */
    collectionSlug?: string
    words: EffectWords
    /** What saving the settings moves, and which of them cause it. */
    preview: ChangePreview | null
    saving: boolean
    error: string | null
    onSave: () => void
    onDismiss: () => void
}

/** The Move dialog of a save of settings that an output template names downloaded files by, such as a collection's
 *  name or its creator's: what changed, from → to, and where each file moves. Saving moves them right away, so the
 *  dialog asks before the save; closing it goes back to editing. */
export default function SettingsMoveDialog({
    open, what, collectionSlug = '', words, preview, saving, error, onSave, onDismiss,
}: Props) {
    const rules = useFileChangeRules()
    return (
        <ConfirmDialog
            open={open}
            title={`Move ${what}?`}
            onDismiss={onDismiss}
            dismissOnOverlayClick={!saving}
            icon={faIcon('fass', 'arrow-right-arrow-left')}
            className="change-preview move-sections-dialog"
            cancelButton={{label: 'Keep editing', disabled: saving}}
            confirmButton={{
                label: saving ? 'Saving…' : 'Save and move', onClick: onSave, className: 'btn btn-primary',
                disabled: saving || !preview || !!preview.noRoom,
            }}
        >
            <p className="help">
                Your Local Media Profiles name the downloaded files by what you changed, so saving {rules.moves
                    ? 'moves them to their new paths'
                    : 'renames the ones that keep their folder; the others stay where they are, as VODLoft may not move downloaded files'}
                {rules.rewrites ? ' and writes their metadata again.' : '.'}
            </p>
            {preview && (
                <section className="move-sections-collection">
                    {preview.noRoom && <p className="error" role="alert">{preview.noRoom}</p>}
                    <MoveCauses collectionSlug={collectionSlug} causes={preview.causes}/>
                    <Steps>
                        <EffectSteps effects={preview.effects} words={words}/>
                    </Steps>
                </section>
            )}
            {error && <p className="error" role="alert">{error}</p>}
        </ConfirmDialog>
    )
}
