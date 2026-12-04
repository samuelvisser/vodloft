import {createContext, useCallback, useContext, useId, useState, type ReactNode} from 'react'
import type {IconProp} from '@fortawesome/fontawesome-svg-core'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'

import {faIcon} from '../../../icons/faIcon'
import {useLoadMoreOnScroll} from '../../../lib/useLoadMoreOnScroll'
import type {IdentificationChange, ProfileFilesChange} from '../../../types/schemas/change_preview'
import './ChangePreview.css'

/** The parts of every review that says what a save does: one framed row per thing it does, and the episodes it
 * touches, such as the ones that get a new number. They show under an element with the change-preview class, which
 * ``ChangePreview.css`` styles. */


// Shown before the list is opened up.
const EXAMPLES = 3
// Rows added each time the end of the opened list scrolls into view.
const PAGE = 50

/** A few episodes by their titles, which open up into a list of all of them, as ``ChangeList`` does. */
export function TitleList({titles, total}: {titles: string[], total: number}) {
    return <ChangeList changes={titles.map((title) => ({title, before: '', after: ''}))} total={total} titlesOnly/>
}

/** A few renumbered episodes, which open up into a list of all of them that renders more as it scrolls. */
export function ChangeList({changes, total = changes.length, titlesOnly = false}: {
    changes: IdentificationChange[]
    /** How many there are, when ``changes`` holds only the first of them. */
    total?: number
    titlesOnly?: boolean
}) {
    const [shown, setShown] = useState(EXAMPLES)
    const all = shown > EXAMPLES
    const more = useCallback(() => setShown((current) => Math.min(changes.length, current + PAGE)), [changes.length])
    const {rootRef, endRef} = useLoadMoreOnScroll<HTMLUListElement, HTMLLIElement>(all && shown < changes.length, more)
    return (
        <>
            <ul ref={rootRef} className={`change-preview-examples${all ? ' is-all' : ''}`}>
                {changes.slice(0, shown).map((change, index) => (
                    <li key={index} className={titlesOnly ? 'is-title-only' : undefined}>
                        {!titlesOnly && (
                            <>
                                <span className="change-preview-before">{change.before}</span>
                                <span className="change-preview-arrow" aria-label="becomes">→</span>
                                <b className="change-preview-after">{change.after}</b>
                            </>
                        )}
                        <span className="change-preview-title">{change.title}</span>
                    </li>
                ))}
                {all && shown < changes.length && (
                    <li ref={endRef} className="change-preview-end" role="status">
                        <FontAwesomeIcon icon={faIcon('fass', 'spinner')} spin aria-hidden="true"/>
                        Loading more…
                    </li>
                )}
            </ul>
            {total > EXAMPLES && (all ? (
                <button type="button" className="change-preview-show-fewer" aria-expanded={true} onClick={() => setShown(EXAMPLES)}>
                    Show fewer
                    <FontAwesomeIcon icon={faIcon('fass', 'chevron-up')}/>
                </button>
            ) : (
                <button type="button" className="btn change-preview-show-all" aria-expanded={false} onClick={more}>
                    {total > changes.length ? `Show the newest ${changes.length.toLocaleString()}` : `Show all ${total.toLocaleString()}`}
                    <FontAwesomeIcon icon={faIcon('fass', 'chevron-down')}/>
                </button>
            ))}
        </>
    )
}

/** A setting as it was and as it becomes, as two chips with an arrow between them. */
export function ChangeChips({before, after}: {before: ReactNode, after: ReactNode}) {
    return (
        <p className="change-preview-change">
            <span className="change-preview-chip">{before}</span>
            <span className="change-preview-arrow" aria-label="to">→</span>
            <span className="change-preview-chip is-target">{after}</span>
        </p>
    )
}

/** Whether the steps below fold to one line each, which opens to show its details: on a phone, where a list of them
 * otherwise runs off the screen. A step that warns starts open. */
export const FoldSteps = createContext(false)

/** The things a save does, one framed row (``Step``) each. */
export function Steps({children}: {children: ReactNode}) {
    return <ul className="change-preview-steps">{children}</ul>
}

/** One thing the change does: an icon, what it is, and how many it touches. */
export function Step({icon, headline, detail, value, danger = false, children}: {
    /** How many it touches, or a word where that is not known yet, such as After. */
    icon: IconProp; headline: string; detail: ReactNode; value: number | string; danger?: boolean; children?: ReactNode
}) {
    const folds = useContext(FoldSteps) && (!!detail || !!children)
    const [open, setOpen] = useState(danger)
    const moreId = useId()
    const folded = folds && !open
    const text = (
        <>
            <span className="change-preview-step-icon" aria-hidden="true"><FontAwesomeIcon icon={icon}/></span>
            <span className="change-preview-step-text">
                <b>{headline}</b>
                {!folded && detail && <span>{detail}</span>}
            </span>
            <span className={`change-preview-step-count${typeof value === 'string' ? ' is-text' : ''}`}>
                {typeof value === 'number' ? value.toLocaleString() : value}
            </span>
        </>
    )
    return (
        <li className={`change-preview-step${danger ? ' is-danger' : ''}${folds ? ' is-foldable' : ''}`}>
            {folds ? (
                <button type="button" className="change-preview-step-fold" aria-expanded={open} aria-controls={moreId}
                        onClick={() => setOpen((current) => !current)}>
                    {text}
                </button>
            ) : text}
            {children && !folded && <div id={moreId} className="change-preview-step-more">{children}</div>}
        </li>
    )
}

/** The files a save renames and the files whose metadata it writes again, over every Local Media Profile. ``renames``
 * and ``rewrites`` leave either out, such as when the user chose to keep the numbers that rename them. */
export function ProfileFileSteps({profiles, renames = true, rewrites = true}: {
    profiles: ProfileFilesChange[]; renames?: boolean; rewrites?: boolean
}) {
    const files = renames ? profiles.reduce((sum, profile) => sum + profile.filesRenamed, 0) : 0
    const metadata = rewrites ? profiles.reduce((sum, profile) => sum + profile.metadataRewritten, 0) : 0
    return (
        <>
            {files > 0 && (
                <Step
                    icon={faIcon('fass', 'file-pen')}
                    headline="Files renamed"
                    detail={`In ${names(profiles.filter((profile) => profile.filesRenamed > 0).map((profile) => profile.name))}.`}
                    value={files}
                />
            )}
            {metadata > 0 && (
                <Step
                    icon={faIcon('fass', 'tags')}
                    headline="Metadata rewritten"
                    detail="In and next to the downloaded files, without downloading them again."
                    value={metadata}
                />
            )}
        </>
    )
}

export function names(items: string[]) {
    if (items.length <= 1) return items.join('')
    return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`
}
