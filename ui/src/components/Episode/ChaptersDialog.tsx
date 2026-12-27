import {useEffect, useId, useMemo, useRef, useState} from 'react'
import {useFieldArray, useForm} from 'react-hook-form'
import {zodResolver} from '@hookform/resolvers/zod'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'

import {apiUrl} from '../../lib/api'
import {formatChapterTime, parseChapterTime} from '../../lib/chapterTime'
import {nameInText} from '../../lib/nameInText'
import type {CollectionWords} from '../../lib/collectionWords'
import {postDraft, usePreview} from '../../lib/usePreview'
import {faIcon} from '../../icons/faIcon'
import {buildServerAwareSubmit} from '../../utils/buildServerAwareSubmit'
import {
    type Chapter, ChapterFilesPreviewSchema, chaptersFormSchema, type ChaptersFormIn, type ChaptersFormOut,
    type EpisodeChapters, EpisodeChaptersSchema,
} from '../../types/schemas/episode_chapters'
import {useDialogFocus, useOverlayClick} from '../Modal/useDialogFocus'
import {useDismissOnEscape} from '../Modal/useDismissOnEscape'
import {useNarrow} from '../CollectionSeasons/seasonsSettings'
import {names, Step, Steps, titleItems, type StepItems} from '../common/ChangePreview/ChangeSteps'
import LoadingNote from '../common/LoadingNote'
import ChapterTimeline from './ChapterTimeline'
import '../common/ChangePreview/ChangePreview.css'
import '../CollectionSeasons/SeasonsDialog.css'
import './Chapters.css'

type Row = NonNullable<ChaptersFormIn['chapters']>[number]

/** The rows the editor opens with: each chapter's start as people write it, keyed by its place, so the review can
 * tell what changed. */
function rowsOf(chapters: Chapter[], duration: number): Row[] {
    const long = duration >= 3600
    return chapters.map((chapter, index) => ({key: String(index), title: chapter.title, start: formatChapterTime(chapter.start, {long})}))
}

/** The chapters of the form as the server takes them, in order of their start. */
function requestChapters(rows: ChaptersFormOut['chapters']) {
    return rows
        .map((row) => ({title: row.title.trim(), start: parseChapterTime(row.start) ?? 0}))
        .sort((a, b) => a.start - b.start)
}

type ChapterChange = {added: string[], removed: string[], changed: {title: string, before: string, after: string}[]}

/** What the user changed, chapter by chapter, against the chapters the editor opened with. */
function chapterChanges(rows: ChaptersFormOut['chapters'], opened: Chapter[], long: boolean): ChapterChange {
    const kept = new Set<string>()
    const added: string[] = []
    const changed: ChapterChange['changed'] = []
    for (const row of rows) {
        const before = row.key ? opened[Number(row.key)] : undefined
        if (!before) {
            added.push(`${row.start.trim()} ${row.title.trim()}`)
            continue
        }
        kept.add(row.key)
        const start = parseChapterTime(row.start) ?? 0
        const was = `${formatChapterTime(before.start, {long})} ${before.title}`
        const now = `${formatChapterTime(start, {long})} ${row.title.trim()}`
        if (was !== now) changed.push({title: row.title.trim(), before: was, after: now})
    }
    const removed = opened
        .filter((_chapter, index) => !kept.has(String(index)))
        .map((chapter) => `${formatChapterTime(chapter.start, {long})} ${chapter.title}`)
    return {added, removed, changed}
}

function changeList(changes: ChapterChange['changed']): StepItems {
    return {
        count: changes.length,
        className: 'change-preview-examples',
        render: (index) => (
            <li>
                <span className="change-preview-before">{changes[index].before}</span>
                <span className="change-preview-arrow" aria-label="becomes">→</span>
                <b className="change-preview-after">{changes[index].after}</b>
            </li>
        ),
    }
}

/** The chapter editor of one episode, beside the Seasons dialog: the chapters on the video's timeline and one row
 * each, to retitle, move, add and remove, and the Site's chapters to go back to. Nothing is saved until the second
 * step, which shows what changes and which downloaded files get the new chapters. */
export default function ChaptersDialog({open, episodeSlug, episodeTitle, chapters: view, otherSeasons, words, onDismiss, onSaved}: {
    open: boolean
    episodeSlug: string
    episodeTitle: string
    chapters: EpisodeChapters
    /** The other seasons the same video is in, whose episodes get the same chapters. */
    otherSeasons: string[]
    words: CollectionWords
    onDismiss: () => void
    onSaved: (saved: EpisodeChapters) => void
}) {
    const titleId = useId()
    const narrow = useNarrow()
    const {duration, siteName} = view
    const long = duration >= 3600
    const schema = useMemo(() => chaptersFormSchema(duration), [duration])
    const form = useForm<ChaptersFormIn, unknown, ChaptersFormOut>({
        resolver: zodResolver(schema),
        defaultValues: {chapters: rowsOf(view.chapters, duration)},
    })
    const {register, control, handleSubmit, reset, setValue, getValues, watch, formState: {errors, isSubmitting, isDirty}} = form
    const {fields, append, remove, replace} = useFieldArray({control, name: 'chapters'})
    const [reviewing, setReviewing] = useState<ChaptersFormOut | null>(null)
    const [focused, setFocused] = useState<number | null>(null)
    const rowsRef = useRef<HTMLOListElement>(null)

    useEffect(() => {
        if (!open) return
        reset({chapters: rowsOf(view.chapters, duration)})
        setReviewing(null)
        setFocused(null)
    }, [open, view, duration, reset])

    const rows = watch('chapters') ?? []
    // The rows on the timeline, in order of their start, as they will be saved.
    const timeline = rows
        .map((row) => ({title: row.title, start: parseChapterTime(row.start ?? '')}))
        .filter((row): row is {title: string, start: number} => row.start !== null)
        .sort((a, b) => a.start - b.start)

    const draft = reviewing ? JSON.stringify({chapters: requestChapters(reviewing.chapters)}) : null
    const {data: files, error: filesError} = usePreview({
        key: ['episode', episodeSlug, 'chaptersPreview'],
        draft,
        settleMs: 0,
        request: postDraft(`${apiUrl()}/episodes/${encodeURIComponent(episodeSlug)}/chapters/preview`),
        schema: ChapterFilesPreviewSchema,
        failure: 'VODLoft could not look up what happens to the downloaded files.',
    })

    const save = buildServerAwareSubmit<ChaptersFormIn, ChaptersFormOut, EpisodeChapters>(form, async (values) => fetch(
        `${apiUrl()}/episodes/${encodeURIComponent(episodeSlug)}/chapters`,
        {
            method: 'PUT', credentials: 'include', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({chapters: requestChapters(values.chapters)}),
        },
    ), {
        parseSuccess: async (response) => EpisodeChaptersSchema.parse(await response.json()),
        fallbackField: 'chapters',
        genericMessage: 'Could not save the chapters',
        onSuccess: (saved) => {
            onSaved(saved)
            onDismiss()
        },
    })

    const onSubmit = handleSubmit(async (values) => {
        if (!reviewing) {
            setReviewing(values)
            return
        }
        await save()
        const {errors: refused} = form.formState
        if (Object.keys(refused).some((field) => field !== 'root')) setReviewing(null)
    })

    useDismissOnEscape(onDismiss, !isSubmitting, open)
    const dialog = useRef<HTMLDivElement>(null)
    const onDialogKeyDown = useDialogFocus(dialog, open)
    const overlay = useOverlayClick(() => {
        if (!isSubmitting && !isDirty) onDismiss()
    })

    if (!open) return null

    const focusRow = (index: number) => {
        setFocused(index)
        rowsRef.current?.querySelectorAll<HTMLInputElement>('.chapters-dialog-title input')[index]?.focus()
    }
    /** Keep the rows in the order of their start, once a start the user typed is a time. */
    const sortRows = () => {
        const current = getValues('chapters') ?? []
        const starts = current.map((row) => parseChapterTime(row.start ?? ''))
        if (starts.some((start) => start === null)) return
        const sorted = current
            .map((row, index) => ({row, start: starts[index] as number}))
            .sort((a, b) => a.start - b.start)
            .map(({row}) => row)
        if (sorted.some((row, index) => row !== current[index])) replace(sorted)
    }
    const addChapter = () => {
        // A new chapter halfway into the last one, or at the start of a video without chapters.
        const last = timeline[timeline.length - 1]
        const start = last ? Math.floor((last.start + Math.max(duration, last.start + 2)) / 2) : 0
        append({key: '', title: '', start: formatChapterTime(start, {long})}, {focusName: `chapters.${fields.length}.title`})
    }
    const useSiteChapters = () => {
        // A chapter the editor opened with that is the Site's too keeps its place, so it does not show as new.
        const site = view.siteChapters ?? []
        setValue('chapters', rowsOf(site, duration).map((row, index) => {
            const same = view.chapters.findIndex((chapter) => (
                chapter.title === site[index].title && Math.abs(chapter.start - site[index].start) < 0.001
            ))
            return {...row, key: same >= 0 ? String(same) : ''}
        }), {shouldDirty: true})
    }
    const opened = view.chapters
    const siteChapters = view.siteChapters
    const sameAsSite = siteChapters !== null && siteChapters.length === timeline.length
        && siteChapters.every((chapter, index) => (
            chapter.title === timeline[index].title.trim() && Math.abs(chapter.start - timeline[index].start) < 0.001
        ))
    const changes = reviewing ? chapterChanges(reviewing.chapters, opened, long) : null
    const written = files?.written.reduce((sum, profile) => sum + profile.files, 0) ?? 0
    const chaptersError = errors.chapters?.message ?? errors.chapters?.root?.message

    return (
        <div className="modal-overlay" role="presentation" {...overlay}>
            <div className={`modal chapters-dialog${narrow ? ' is-sheet' : ''}`} role="dialog" aria-modal="true" aria-labelledby={titleId}
                 ref={dialog} tabIndex={-1} onKeyDown={onDialogKeyDown} onClick={(event) => event.stopPropagation()}>
                <div className="modal-header seasons-dialog-header">
                    <h2 id={titleId} className="modal-title">Chapters of {nameInText(episodeTitle)}</h2>
                    <ol className="seasons-dialog-steps" aria-label="Steps">
                        <li className={reviewing ? 'is-done' : 'is-current'} aria-current={reviewing ? undefined : 'step'}>
                            <span aria-hidden="true">{reviewing ? <FontAwesomeIcon icon={faIcon('fass', 'check')}/> : '1'}</span>
                            Chapters
                        </li>
                        <li className={reviewing ? 'is-current' : undefined} aria-current={reviewing ? 'step' : undefined}>
                            <span aria-hidden="true">2</span>
                            Review what changes
                        </li>
                    </ol>
                </div>
                <form onSubmit={onSubmit} noValidate>
                    <div className="chapters-dialog-content">
                        {errors.root && <div className="form-error-card" role="alert">{String(errors.root.message)}</div>}
                        {reviewing && changes ? (
                            <div className="seasons-review change-preview">
                                <Steps>
                                    {changes.added.length > 0 && (
                                        <Step icon={faIcon('fass', 'plus')} headline="Chapters added" detail={null}
                                              value={changes.added.length} items={titleItems(changes.added)}/>
                                    )}
                                    {changes.changed.length > 0 && (
                                        <Step icon={faIcon('fass', 'pen')} headline="Chapters changed" detail={null}
                                              value={changes.changed.length} items={changeList(changes.changed)}/>
                                    )}
                                    {changes.removed.length > 0 && (
                                        <Step icon={faIcon('fass', 'trash')} headline="Chapters removed" detail={null}
                                              value={changes.removed.length} items={titleItems(changes.removed)}/>
                                    )}
                                    {sameAsSite && view.edited && (
                                        <Step icon={faIcon('fass', 'rotate-left')} headline={`${siteName}'s chapters again`}
                                              detail={`The chapters follow ${siteName} again, also when ${siteName} changes them later.`}
                                              value={timeline.length}/>
                                    )}
                                    {otherSeasons.length > 0 && (
                                        <Step icon={faIcon('fass', 'clone')} headline={`Also in its other ${words.season.plural}`}
                                              detail={`The same ${words.episode.singular} in ${names(otherSeasons)} gets these chapters too.`}
                                              value={otherSeasons.length}/>
                                    )}
                                    {files && written > 0 && (
                                        <Step icon={faIcon('fass', 'file-pen')} headline="Chapters written into files"
                                              detail={`In ${names(files.written.map((profile) => profile.name))}, right after you save, without downloading them again.`}
                                              value={written}/>
                                    )}
                                    {files && files.unchanged > 0 && (
                                        <Step icon={faIcon('fass', 'file')} headline="Files that keep their chapters"
                                              detail={files.mayNotWrite
                                                  ? 'VODLoft doesn\'t change downloaded files (Settings › Downloads), so only new downloads get these chapters.'
                                                  : 'Their Local Media Profile keeps no chapters, their format can\'t hold them, they have these already, or VODLoft can\'t tell where the chapters go in them.'}
                                              value={files.unchanged}/>
                                    )}
                                </Steps>
                                {filesError && <p className="error" role="alert">{filesError.message}</p>}
                                {!files && !filesError && view.downloads > 0 && <LoadingNote>Looking at the downloaded files…</LoadingNote>}
                                {changes.added.length + changes.changed.length + changes.removed.length === 0 && !(sameAsSite && view.edited) && (
                                    <p className="chapters-dialog-muted" role="status">Only the order changed.</p>
                                )}
                            </div>
                        ) : (
                            <>
                                <div className="chapters-dialog-source">
                                    <p className="chapters-dialog-muted">
                                        {!view.edited && siteChapters !== null && siteChapters.length > 0
                                            ? `${siteName}'s chapters. Once you change them, the ${words.episode.singular} keeps yours instead, also when ${siteName} changes its own.`
                                            : siteChapters === null
                                                ? `VODLoft doesn't know ${siteName}'s chapters for this ${words.episode.singular} yet.`
                                                : siteChapters.length === 0
                                                    ? `${siteName} has no chapters for this ${words.episode.singular}. Yours are kept in VODLoft.`
                                                    : `Your own chapters, in place of ${siteName}'s ${siteChapters.length === 1 ? 'chapter' : `${siteChapters.length} chapters`}.`}
                                    </p>
                                    {siteChapters !== null && siteChapters.length > 0 && !sameAsSite && (
                                        <button type="button" className="btn btn-small" onClick={useSiteChapters}>
                                            <FontAwesomeIcon icon={faIcon('fass', 'rotate-left')} aria-hidden="true"/> Use {siteName}'s chapters
                                        </button>
                                    )}
                                </div>
                                <ChapterTimeline chapters={timeline} duration={duration} onPick={(index) => {
                                    // The timeline is in order of the starts; the rows are too once sorted.
                                    focusRow(index)
                                }}/>
                                <ol className="chapters-dialog-list" ref={rowsRef} aria-label="Chapters">
                                    {fields.length === 0 && (
                                        <li className="chapters-dialog-empty chapters-dialog-muted">
                                            No chapters. Players show the {words.episode.singular} as one piece.
                                        </li>
                                    )}
                                    {fields.map((field, index) => {
                                        const row = rows[index]
                                        const before = row?.key ? opened[Number(row.key)] : undefined
                                        const start = parseChapterTime(row?.start ?? '')
                                        const next = timeline.find((chapter) => start !== null && chapter.start > start)
                                        const end = start === null ? null : next ? next.start : duration
                                        const changed = !!before && (before.title !== row?.title?.trim() || start === null || Math.abs(before.start - start) >= 0.001)
                                        const startError = errors.chapters?.[index]?.start?.message
                                        const titleError = errors.chapters?.[index]?.title?.message
                                        return (
                                            <li key={field.id} className={`chapters-dialog-row${focused === index ? ' is-focused' : ''}`}
                                                onFocus={() => setFocused(index)}>
                                                <span className="chapters-dialog-number" aria-hidden="true">{index + 1}</span>
                                                <span className="chapters-dialog-field chapters-dialog-start">
                                                    <input
                                                        className="input" inputMode="decimal" autoComplete="off"
                                                        aria-label={`Start of chapter ${index + 1}`} placeholder="0:00"
                                                        aria-invalid={startError ? true : undefined}
                                                        {...register(`chapters.${index}.start`, {onBlur: sortRows})}
                                                    />
                                                    {startError && <span className="error" role="alert">{startError}</span>}
                                                </span>
                                                <span className="chapters-dialog-field chapters-dialog-title">
                                                    <input
                                                        className="input" autoComplete="off" maxLength={200}
                                                        aria-label={`Title of chapter ${index + 1}`} placeholder="Title"
                                                        aria-invalid={titleError ? true : undefined}
                                                        {...register(`chapters.${index}.title`)}
                                                    />
                                                    {titleError && <span className="error" role="alert">{titleError}</span>}
                                                    <span className="chapters-dialog-about">
                                                        {!before && <span className="seasons-dialog-badge">New</span>}
                                                        {changed && <span className="seasons-dialog-badge is-changed">Changed</span>}
                                                        {end !== null && duration > 0 && <span>Until {formatChapterTime(end, {long})}</span>}
                                                    </span>
                                                </span>
                                                <button type="button" className="chapters-dialog-remove" title="Remove"
                                                        aria-label={`Remove chapter ${index + 1}${row?.title ? `, ${row.title}` : ''}`}
                                                        onClick={() => remove(index)}>
                                                    <FontAwesomeIcon icon={faIcon('fass', 'trash')} aria-hidden="true"/>
                                                </button>
                                            </li>
                                        )
                                    })}
                                </ol>
                                {chaptersError && <div className="error" role="alert">{chaptersError}</div>}
                                <div>
                                    <button type="button" className="btn btn-small" onClick={addChapter}>
                                        <FontAwesomeIcon icon={faIcon('fass', 'plus')} aria-hidden="true"/> Add chapter
                                    </button>
                                </div>
                            </>
                        )}
                    </div>
                    <div className="modal-actions">
                        {reviewing && (
                            <button type="button" className="btn seasons-dialog-back" onClick={() => setReviewing(null)} disabled={isSubmitting}>
                                <FontAwesomeIcon icon={faIcon('fass', 'arrow-left')} aria-hidden="true"/> Back
                            </button>
                        )}
                        <button type="button" className="btn" onClick={onDismiss} disabled={isSubmitting}>Cancel</button>
                        {reviewing ? (
                            <button type="submit" className="btn btn-primary" disabled={isSubmitting || (!files && !filesError && view.downloads > 0)}>
                                {isSubmitting ? 'Saving…' : 'Save chapters'}
                            </button>
                        ) : (
                            <button type="submit" className="btn btn-primary" disabled={!isDirty}>
                                Next <FontAwesomeIcon icon={faIcon('fass', 'arrow-right')} aria-hidden="true"/>
                            </button>
                        )}
                    </div>
                </form>
            </div>
        </div>
    )
}
