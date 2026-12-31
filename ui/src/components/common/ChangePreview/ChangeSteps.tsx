import {createContext, Fragment, useCallback, useContext, useId, useState, type ReactNode} from 'react'
import type {IconProp} from '@fortawesome/fontawesome-svg-core'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'

import {faIcon} from '../../../icons/faIcon'
import {useLoadMoreOnScroll} from '../../../lib/useLoadMoreOnScroll'
import type {DeletedFile, IdentificationChange, ProfileFilesChange} from '../../../types/schemas/change_preview'
import './ChangePreview.css'

/** The parts of every review that says what a save does: one framed row per thing it does, and the episodes it
 * touches, such as the ones that get a new number. They show under an element with the change-preview class, which
 * ``ChangePreview.css`` styles. */


// Items an opened step shows at first, and how many more each time the end of its list scrolls into view.
const FIRST = 5
const PAGE = 25

/** What a step lists when it is opened, such as the files it moves: one ``<li>`` per item, rendered only once it is
 * shown, so a list of thousands opens at once. */
export type StepItems = {
    count: number
    render: (index: number) => ReactNode
    /** A class for the list, such as the one that lines up renumbered episodes' numbers. */
    className?: string
}

/** Episodes by their titles. */
export function titleItems(titles: string[]): StepItems {
    return {
        count: titles.length,
        render: (index) => <li className="change-preview-item">{titles[index]}</li>,
    }
}

/** Episodes that get a new number: old number, new number, title. */
export function changeItems(changes: IdentificationChange[]): StepItems {
    return {
        count: changes.length,
        className: 'change-preview-examples',
        render: (index) => {
            const change = changes[index]
            return (
                <li>
                    <span className="change-preview-before">{change.before}</span>
                    <span className="change-preview-arrow" aria-label="becomes">→</span>
                    <b className="change-preview-after">{change.after}</b>
                    <span className="change-preview-title">{change.title}</span>
                </li>
            )
        },
    }
}

/** Files a step deletes: each episode's title, with its file's path. */
export function deletedFileItems(files: DeletedFile[]): StepItems {
    return {
        count: files.length,
        render: (index) => (
            <li className="change-preview-item is-file">
                <b>{files[index].title}</b>
                <code>{files[index].path}</code>
            </li>
        ),
    }
}

/** An opened step's items: the first few, a button to show the others, which then scroll and render more as their end
 * comes into view. Closing the step hides them all again. */
function StepList({items}: {items: StepItems}) {
    const [shown, setShown] = useState(Math.min(FIRST, items.count))
    const all = shown > FIRST
    const more = useCallback(() => setShown((current) => Math.min(items.count, current + PAGE)), [items.count])
    const {rootRef, endRef} = useLoadMoreOnScroll<HTMLUListElement, HTMLLIElement>(all && shown < items.count, more)
    return (
        <>
            <ul ref={rootRef} className={`change-preview-items${items.className ? ` ${items.className}` : ''}${all ? ' is-all' : ''}`}>
                {Array.from({length: shown}, (_, index) => <Fragment key={index}>{items.render(index)}</Fragment>)}
                {all && shown < items.count && (
                    <li ref={endRef} className="change-preview-end" role="status">
                        <FontAwesomeIcon icon={faIcon('fass', 'spinner')} spin aria-hidden="true"/>
                        Loading more…
                    </li>
                )}
            </ul>
            {!all && items.count > FIRST && (
                <button type="button" className="btn change-preview-show-all" onClick={more}>
                    Show the other {(items.count - FIRST).toLocaleString()}
                    <FontAwesomeIcon icon={faIcon('fass', 'chevron-down')}/>
                </button>
            )}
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

/** One thing the change does: an icon, what it is, and how many it touches. A step with ``items`` opens to list them,
 * and shows only its count until then. */
export function Step({icon, headline, detail, value, danger = false, items}: {
    /** How many it touches, or a word where that is not known yet, such as After. */
    icon: IconProp; headline: string; detail: ReactNode; value: number | string; danger?: boolean; items?: StepItems
}) {
    const listed = !!items && items.count > 0
    const folds = useContext(FoldSteps) && !!detail
    const opens = listed || folds
    const [open, setOpen] = useState(false)
    const moreId = useId()
    const text = (
        <>
            <span className="change-preview-step-icon" aria-hidden="true"><FontAwesomeIcon icon={icon}/></span>
            <span className="change-preview-step-text">
                <b>{headline}</b>
                {!(folds && !open) && detail && <span>{detail}</span>}
            </span>
            <span className={`change-preview-step-count${typeof value === 'string' ? ' is-text' : ''}`}>
                {typeof value === 'number' ? value.toLocaleString() : value}
            </span>
            {opens && (
                <span className="change-preview-step-chevron" aria-hidden="true">
                    <FontAwesomeIcon icon={open ? faIcon('fass', 'chevron-up') : faIcon('fass', 'chevron-down')}/>
                </span>
            )}
        </>
    )
    return (
        <li className={`change-preview-step${danger ? ' is-danger' : ''}${opens ? ' opens' : ''}`}>
            {opens ? (
                <button type="button" className="change-preview-step-head" aria-expanded={open}
                        aria-controls={listed ? moreId : undefined} onClick={() => setOpen((current) => !current)}>
                    {text}
                </button>
            ) : <div className="change-preview-step-head">{text}</div>}
            {open && listed && <div id={moreId} className="change-preview-step-more"><StepList items={items}/></div>}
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
