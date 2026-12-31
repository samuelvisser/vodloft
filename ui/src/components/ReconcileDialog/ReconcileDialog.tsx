import {useEffect, useState} from 'react'
import {useQueryClient} from '@tanstack/react-query'
import {Link} from 'react-router-dom'
import toast from '../../lib/toast'

import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import MoveCauses from '../common/ChangePreview/MoveCauses'
import EffectSteps, {RenumberSwitch} from '../common/ChangePreview/EffectSteps'
import {faIcon} from '../../icons/faIcon'
import {reconcile} from '../../lib/queries'
import {apiUrl} from '../../lib/api'
import {previewChanged, usePreview} from '../../lib/usePreview'
import {MovePreviewSchema} from '../../types/schemas/reconcile'
import {collectionWords} from '../../lib/collectionWords'
import {Steps} from '../common/ChangePreview/ChangeSteps'
import type {MovePreview, ReconcileResult} from '../../types/schemas/reconcile'
import LoadingNote from '../common/LoadingNote'
import {useFileChangeRules} from '../../lib/fileChanges'

type Props = {
    open: boolean
    /** The API path of what moves: `/collections/<slug>` or `/episodes/<slug>`. */
    path: string
    /** What moves, such as "the episodes of Northwind Workshop". */
    what: string
    onDismiss: () => void
    onDone?: (result: ReconcileResult) => void | Promise<void>
}

/** Asks before the Move action of a collection or one episode puts its Moved episodes in the seasons they belong in
 *  now, saying what moves where and what is numbered, renamed and rewritten again. */
export default function ReconcileDialog({open, path, what, onDismiss, onDone}: Props) {
    const queryClient = useQueryClient()
    const rules = useFileChangeRules()
    const [renumber, setRenumber] = useState(true)
    const [error, setError] = useState<string | null>(null)
    useEffect(() => {
        if (open) {
            setRenumber(true)
            setError(null)
        }
    }, [open])

    const {data: preview, isLoading, isError, error: previewError, refetch} = usePreview({
        key: ['reconcilePreview'],
        draft: open ? path : null,
        settleMs: 0,
        request: (moved, signal) => fetch(`${apiUrl()}${moved}/reconcile/preview`, {method: 'POST', credentials: 'include', signal}),
        schema: MovePreviewSchema,
        failure: 'VODLoft could not look up what moves.',
        // While VODLoft works on the collection, such as listing it again after a saved change, the preview waits.
        busy: (found) => !!found.busy,
    })
    const ready = preview && !preview.busy
    const nothing = ready && preview.effects.moved.length === 0

    const confirm = async () => {
        setError(null)
        try {
            const result = await reconcile(path, preview ? {[preview.slug]: renumber} : {}, preview?.fingerprint)
            toast.success(`Moving ${what}`)
            await Promise.all([
                queryClient.invalidateQueries({queryKey: ['collection']}),
                queryClient.invalidateQueries({queryKey: ['episode']}),
                queryClient.invalidateQueries({queryKey: ['attention']}),
                queryClient.invalidateQueries({queryKey: ['collections']}),
            ])
            await onDone?.(result)
            onDismiss()
        } catch (exc) {
            setError(exc instanceof Error ? exc.message : 'VODLoft could not move them.')
            // What moves changed since the user looked: show it again, to move once more.
            if (previewChanged(exc)) await refetch()
        }
    }

    return (
        <ConfirmDialog
            open={open}
            title={`Move ${what}?`}
            onDismiss={onDismiss}
            icon={faIcon('fass', 'arrow-right-arrow-left')}
            className="change-preview move-sections-dialog"
            confirmButton={{label: 'Move', onClick: confirm, className: 'btn btn-primary', disabled: !ready || nothing || !!preview?.noRoom}}
        >
            <p className="help">
                {rules.moves
                    ? 'What is downloaded waits where it is until you move it: moving renames its files into their new place, or downloads it again there when that place downloads it with another Local Media Profile.'
                    : `Moving puts them in their new place in VODLoft. Their downloaded files stay where they are, as VODLoft may not move downloaded files${rules.renames ? '; only a file that keeps its folder is renamed' : ''}.`}
            </p>
            {isLoading && (
                <LoadingNote>
                    Looking at what changes…
                </LoadingNote>
            )}
            {isError && (
                <p className="error" role="alert">
                    {previewError instanceof Error && !(previewError instanceof TypeError) && previewError.message
                        ? previewError.message : 'VODLoft could not look up what the move does.'}
                </p>
            )}
            {preview?.busy && (
                <LoadingNote>
                    {preview.busy.text}
                </LoadingNote>
            )}
            {nothing && <p role="status">Everything is where it belongs now: there is nothing to move.</p>}
            {ready && !nothing && <CollectionMoves preview={preview} renumber={renumber} onRenumber={setRenumber}/>}
            {error && <p className="error" role="alert">{error}</p>}
        </ConfirmDialog>
    )
}

/** What the Move action does to the collection, with its switch to number its episodes again. */
export function CollectionMoves({preview, renumber, onRenumber}: {
    preview: MovePreview, renumber: boolean, onRenumber: (again: boolean) => void
}) {
    const words = collectionWords(preview.type)
    return (
        <section className="move-sections-collection" aria-label={preview.title}>
            {preview.noRoom && <p className="error" role="alert">{preview.noRoom}</p>}
            {preview.causes.length > 0 ? <MoveCauses collectionSlug={preview.slug} causes={preview.causes}/> : (
                // Downloads can wait without a recorded change, such as after an older VODLoft placed them differently.
                <p className="help move-reason">
                    <b>Why they move:</b> {preview.seasonsPlan}{' '}
                    Not what you want? Change it under{' '}
                    <Link to={`/edit-collection/${encodeURIComponent(preview.slug)}?seasons=1`}>{words.season.Plural}</Link>
                    {' '}instead of moving them.
                </p>
            )}
            <Steps>
                <EffectSteps effects={preview.effects} words={words} renumber={renumber} filesFollow={preview.filesFollow}/>
            </Steps>
            {preview.renumberOffered && <RenumberSwitch renumber={renumber} onRenumber={onRenumber} words={words}/>}
        </section>
    )
}
