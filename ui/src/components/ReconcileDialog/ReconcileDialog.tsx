import {type ReactNode, useEffect, useState} from 'react'
import {useQueryClient} from '@tanstack/react-query'
import Switch from 'react-switch'
import {Link} from 'react-router-dom'
import toast from '../../lib/toast'

import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import PathChangeList from '../common/ChangePreview/PathChangeList'
import MoveCauses from '../common/ChangePreview/MoveCauses'
import {faIcon} from '../../icons/faIcon'
import {reconcile} from '../../lib/queries'
import {apiUrl} from '../../lib/api'
import {usePreview} from '../../lib/usePreview'
import {MovePreviewSchema} from '../../types/schemas/reconcile'
import {collectionWords} from '../../lib/collectionWords'
import {capitalized} from '../../types/creator'
import {ChangeList, ProfileFileSteps, Step, Steps, TitleList} from '../common/ChangePreview/ChangeSteps'
import type {MovePreview, MovedPart, ReconcileResult} from '../../types/schemas/reconcile'
import LoadingNote from '../common/LoadingNote'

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
    const [renumber, setRenumber] = useState(true)
    const [error, setError] = useState<string | null>(null)
    useEffect(() => {
        if (open) {
            setRenumber(true)
            setError(null)
        }
    }, [open])

    const {data: preview, isLoading, isError, error: previewError} = usePreview({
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
    const nothing = ready && preview.parts.length === 0

    const confirm = async () => {
        setError(null)
        try {
            const result = await reconcile(path, preview ? {[preview.slug]: renumber} : {})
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
        }
    }

    return (
        <ConfirmDialog
            open={open}
            title={`Move ${what}?`}
            onDismiss={onDismiss}
            icon={faIcon('fass', 'arrow-right-arrow-left')}
            className="change-preview move-sections-dialog"
            confirmButton={{label: 'Move', onClick: confirm, className: 'btn btn-primary', disabled: !ready || nothing}}
        >
            <p className="help">
                What is downloaded waits where it is until you move it: moving renames its files into their new place, or
                downloads it again there when that place downloads it with another Local Media Profile.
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
                    {preview.busy}
                </LoadingNote>
            )}
            {nothing && <p role="status">Everything is where it belongs now: there is nothing to move.</p>}
            {ready && !nothing && <CollectionMoves preview={preview} renumber={renumber} onRenumber={setRenumber}/>}
            {error && <p className="error" role="alert">{error}</p>}
        </ConfirmDialog>
    )
}

/** What the Move action does to the collection, with its switch to number its episodes again. A dialog that moves
 * episodes as part of a change of its own, such as the Seasons dialog, says why they move itself (``reason`` off) and
 * adds what else its change does as steps of its own, before and after these. */
export function CollectionMoves({preview, renumber, onRenumber, reason = true, leading, trailing}: {
    preview: MovePreview, renumber: boolean, onRenumber: (again: boolean) => void, reason?: boolean
    leading?: ReactNode, trailing?: ReactNode
}) {
    const {episode, season} = collectionWords(preview.type)
    const renumbered = renumber ? preview.changes : []
    // Kept numbers rename and rewrite nothing, unless files moved, which go where the collection keeps them.
    const touched = renumber || preview.filesFollow
    return (
        <section className="move-sections-collection" aria-label={preview.title}>
            {!reason ? null : preview.causes.length > 0 ? <MoveCauses collectionSlug={preview.slug} causes={preview.causes}/> : (
                // Downloads can wait without a recorded change, such as after an older VODLoft placed them differently.
                <p className="help move-reason">
                    <b>Why they move:</b> {preview.seasonsPlan}{' '}
                    Not what you want? Change it under{' '}
                    <Link to={`/edit-collection/${encodeURIComponent(preview.slug)}?seasons=1`}>{season.Plural}</Link>
                    {' '}instead of moving them.
                </p>
            )}
            <Steps>
                {leading}
                {preview.parts.map((part, index) => <PartStep key={index} part={part} season={season.singular}/>)}
                {renumbered.length > 0 && (
                    <Step icon={faIcon('fass', 'list-ol')} headline={`${episode.Plural} get a new number`} detail={null} value={renumbered.length}>
                        <ChangeList changes={renumbered}/>
                    </Step>
                )}
                <ProfileFileSteps profiles={preview.profiles} renames={touched && renumber} rewrites={touched}/>
                {trailing}
            </Steps>
            {preview.renumberOffered && (
                <label className="change-preview-order">
                    <Switch
                        checked={renumber}
                        onChange={onRenumber}
                        onColor="#0ea5e9" offColor="#d1d5db" uncheckedIcon={false} checkedIcon={false}
                        height={18} width={34} handleDiameter={14}
                    />
                    <span>
                        <b>Number the {episode.plural} again</b>
                        <span className="help">
                            {renumber
                                ? `Numbers each ${season.singular} again, with the ${episode.plural} that moved in it.`
                                : `The ${episode.plural} keep their numbers.`}
                        </span>
                    </span>
                </label>
            )}
        </section>
    )
}

/** The videos of one list that move to another season. */
function PartStep({part, season}: {part: MovedPart, season: string}) {
    const what = part.count === 1 ? part.names.singular : part.names.plural
    const files = part.filesMoved > 0
        ? ` ${part.filesMoved === 1 ? 'Its file moves' : `Their ${part.filesMoved.toLocaleString()} files move`} into its folder, without downloading ${part.filesMoved === 1 ? 'it' : 'them'} again.` : ''
    // The list they are of, unless that is what they are called already.
    const label = part.label.toLocaleLowerCase() === part.names.plural.toLocaleLowerCase() ? '' : `${part.label}.`
    return (
        <Step
            icon={faIcon('fass', 'arrow-right-arrow-left')}
            headline={`${capitalized(what)} ${part.count === 1 ? 'moves' : 'move'} to the ${season} ${part.toSeason}`}
            detail={`${label}${files}`.trim() || undefined}
            value={part.count}
        >
            {part.files.length > 0 ? (
                <PathChangeList
                    changes={part.files.map((file, index) => ({
                        key: index, from: file.fromPath, to: file.toPath,
                        toNote: file.toPath === null ? 'Worked out when the move runs' : undefined,
                        header: <b>{file.title}</b>,
                    }))}
                    fromLabel="Now" toLabel="After" endless
                />
            ) : part.examples.length > 0 && <TitleList titles={part.examples} total={part.count}/>}
        </Step>
    )
}
