import {apiUrl} from '../../../lib/api'
import {collectionWords} from '../../../lib/collectionWords'
import {postDraft, usePreview} from '../../../lib/usePreview'
import {ChangePreviewSchema, effectsEmpty} from '../../../types/schemas/change_preview'
import LoadingNote from '../LoadingNote'
import {Steps} from './ChangeSteps'
import EffectSteps, {type EffectWords} from './EffectSteps'
import './ChangePreview.css'

/** What an action or a save would do, asked of ``path`` with ``draft`` as its body and shown as every preview shows
 * it (``EffectSteps``), for a dialog that has nothing of its own to add: deleting downloads, renaming files.
 * ``draft`` null asks nothing, such as while the dialog is closed or its choices are not complete. */
export default function EffectsPreview({path, draft, nothing, words = collectionWords(null), failure}: {
    /** The API path, such as `/collections/<slug>/delete-downloads/preview`. */
    path: string
    draft: string | null
    /** Said when the change does nothing. */
    nothing: string
    words?: EffectWords
    failure: string
}) {
    const {data: preview, error, isFetching} = usePreview({
        key: ['effectsPreview', path],
        draft,
        settleMs: 0,
        request: postDraft(`${apiUrl()}${path}`),
        schema: ChangePreviewSchema,
        failure,
        keepPrevious: true,
    })
    if (draft === null) return null
    if (error) return <p className="error" role="alert">{error.message}</p>
    if (!preview) return <LoadingNote>Looking at what this does…</LoadingNote>
    if (effectsEmpty(preview.effects)) return <p role="status">{nothing}</p>
    return (
        <div className="change-preview" aria-busy={isFetching}>
            <Steps>
                <EffectSteps effects={preview.effects} words={words}/>
            </Steps>
        </div>
    )
}
