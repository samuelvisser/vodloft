import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'

import {faIcon} from '../../icons/faIcon'
import {joinedNames} from '../../types/creator'
import type {CollectionSeasonsRead, SeasonsReviewRead} from '../../types/schemas/collection_seasons'
import {effectsEmpty} from '../../types/schemas/change_preview'
import {FoldSteps, Steps} from '../common/ChangePreview/ChangeSteps'
import EffectSteps, {RenumberSwitch} from '../common/ChangePreview/EffectSteps'
import {type CauseRow, seasonsRows} from '../common/ChangePreview/MoveCauses'
import type {Words} from './seasonsSettings'
import ProgressSteps from '../common/ProgressSteps'
import type {ProgressStep} from '../../types/progress'
import {useOperations} from '../OperationNotifier/OperationNotifier'
import {presentOperationProgress} from '../../lib/operationProgress'
import {frontendOperationDefinitions} from '../../lib/operationDefinitions'
import LoadingNote from '../common/LoadingNote'

/** The second step of the Seasons dialog: what saving does, in the steps every review shows (``EffectSteps``): the
 * seasons it makes, what moves where and the numbering after it, the videos that get downloaded, the ones that leave,
 * and the downloaded files deleted with them. Nothing is saved until the user agrees to it. */
export default function SeasonsReview({view, review, failed, changes, words, listName, listing, listings = [], renumber, onRenumber, onBack, folded, alone = true}: {
    view: CollectionSeasonsRead
    review: SeasonsReviewRead | undefined
    failed: string | null
    /** What the user changed that the review's causes do not name, such as a season they renamed. */
    changes: CauseRow[]
    words: Words
    /** What the collection's lists are called together, such as creator playlists and links. */
    listName: string
    /** The dialog still lists a list for the review. */
    listing: boolean
    /** What the dialog lists for the review, a step each, while it waits for them. */
    listings?: ProgressStep[]
    renumber: boolean
    onRenumber: (again: boolean) => void
    onBack: () => void
    /** On a phone, each card folds to one line. */
    folded: boolean
    /** The review of one collection on its own; among the reviews of several, what they share is said once above them. */
    alone?: boolean
}) {
    const {season} = words
    if (failed) return <p className="error" role="alert">{failed}</p>
    if (!review) {
        return (
            <LoadingNote>
                Looking at what changes…
            </LoadingNote>
        )
    }
    if (review.busy && listing && listings.length > 0) {
        const done = listings.filter((step) => step.state !== 'running').length
        // The ones still listing first, then the ones that could not be listed, then the ones done.
        const order = {running: 0, failed: 1} as Record<string, number>
        const steps = [...listings].sort((a, b) => (order[a.state] ?? 2) - (order[b.state] ?? 2))
        return (
            <div className="seasons-review-busy">
                <LoadingNote>
                    <span>Listing what you switched on: <b>{done.toLocaleString()} of {listings.length.toLocaleString()}</b> done</span>
                </LoadingNote>
                <ProgressSteps steps={steps} className="is-plain seasons-review-listings" label="Listings"/>
                <p className="help">
                    Once VODLoft knows what is in each of them, this shows exactly what moves. Nothing is saved yet, and
                    going back keeps what is listed.
                </p>
            </div>
        )
    }
    if (review.busy && review.busy.operationId) return <WaitingFor operationId={review.busy.operationId} text={review.busy.text}/>
    if (review.busy) {
        return (
            <LoadingNote>
                {review.busy.text}
            </LoadingNote>
        )
    }
    const {effects} = review
    const rows = [
        ...seasonsRows(view, review.causes),
        ...changes,
        ...effects.deletedSeasons.map((name) => ({key: `deleted-${name}`, setting: name, before: season.singular, after: 'deleted'})),
    ]
    // Removing a season alone changes nothing downloaded: the chips say it.
    const nothing = effectsEmpty({...effects, deletedSeasons: []})
    return (
        <div className="change-preview seasons-review">
            {alone && <SavingDoes/>}
            <Replaces ids={review.replaces}/>
            {review.noRoom && <p className="error" role="alert">{review.noRoom}</p>}
            {rows.length > 0 && (
                <section className="seasons-review-changes" aria-labelledby="seasons-review-changed">
                    <h3 id="seasons-review-changed">What you changed</h3>
                    <ul className="seasons-review-chips" aria-label="What you changed">
                        {rows.map((row) => (
                            <li key={row.key} className="seasons-review-chip">
                                <b>{row.setting}</b>
                                {row.before && <span>{row.before}</span>}
                                <FontAwesomeIcon icon={faIcon('fass', 'arrow-right')} aria-label="to"/>
                                <span>{row.after}</span>
                            </li>
                        ))}
                    </ul>
                </section>
            )}
            {alone && <GoBack onBack={onBack}/>}
            <FoldSteps.Provider value={folded}>
                <Steps>
                    <EffectSteps effects={effects} words={words} renumber={renumber} filesFollow={review.filesFollow} joiningFrom={listName}/>
                </Steps>
                {effects.moved.length > 0 && review.renumberOffered && <RenumberSwitch renumber={renumber} onRenumber={onRenumber} words={words}/>}
            </FoldSteps.Provider>
            {nothing && (
                <p className="seasons-review-nothing" role="status">
                    <FontAwesomeIcon icon={faIcon('fass', 'circle-check')} aria-hidden="true"/>
                    <span>
                        <b>Nothing downloaded moves or leaves</b>
                        <span className="help">Saving only changes where new {words.videos} go.</span>
                    </span>
                </p>
            )}
        </div>
    )
}

/** What saving does, said once above a review. */
/** The work VODLoft still does on the collection that saving stops, and starts again under the new settings. */
function Replaces({ids}: {ids: string[]}) {
    const {operations} = useOperations()
    const labels = [...new Set(ids.flatMap((id) => {
        const operation = operations.find((candidate) => candidate.id === id)
        const definition = operation && (frontendOperationDefinitions as Record<string, {label: string} | undefined>)[operation.kind]
        return definition ? [definition.label.toLowerCase()] : []
    }))]
    if (ids.length === 0) return null
    return (
        <p className="help seasons-review-replaces">
            <FontAwesomeIcon icon={faIcon('fass', 'arrows-rotate')} aria-hidden="true"/>{' '}
            VODLoft is still busy with {labels.length ? <b>{joinedNames(labels.map((label) => ({singular: label, plural: label, a: label}))).plural}</b> : 'earlier work'} on
            this collection. Saving stops it and does again what the new settings still need of it, so you don’t have to wait for it.
        </p>
    )
}

export function SavingDoes() {
    return (
        <p className="help">
            Nothing has changed yet. Saving does all of this at once: what is downloaded is renamed into its new
            place, or downloaded again there when that place uses another Local Media Profile.
        </p>
    )
}

export function GoBack({onBack}: {onBack: () => void}) {
    return (
        <p className="help">
            Not what you want? Go <button type="button" className="seasons-review-back" onClick={onBack}>back</button> and change it.
        </p>
    )
}

/** What a save of seasons settings does now, step by step, while the user waits for it. */
/** The task the review waits for, with the steps of its plan as it goes, and why the review waits for it. */
function WaitingFor({operationId, text}: {operationId: string, text: string}) {
    const {operations} = useOperations()
    const operation = operations.find((candidate) => candidate.id === operationId)
    const progress = presentOperationProgress(operation)
    const steps = progress?.steps ?? []
    const definition = operation && (frontendOperationDefinitions as Record<string, {label: string} | undefined>)[operation.kind]
    return (
        <div className="seasons-review-busy">
            <section className="seasons-saving" aria-live="polite">
                <LoadingNote>
                    <b>{definition?.label ?? 'Working on it'}</b>
                </LoadingNote>
                {steps.length > 0
                    ? <ProgressSteps steps={steps} className="is-plain" label="What VODLoft is doing"/>
                    : progress?.detail && <p className="help">{progress.detail}</p>}
            </section>
            <p className="help">{text}</p>
        </div>
    )
}

export function SavingProgress({steps}: {steps: ProgressStep[]}) {
    const now = steps.find((step) => step.state === 'running')
    return (
        <section className="seasons-saving" aria-live="polite">
            <LoadingNote>
                <b>{now ? now.label : 'Saving'}…</b>
            </LoadingNote>
            {steps.length > 0 && <ProgressSteps steps={steps} className="is-plain" label="What saving does"/>}
        </section>
    )
}
