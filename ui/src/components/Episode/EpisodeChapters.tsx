import {useState} from 'react'
import {useQuery, useQueryClient} from '@tanstack/react-query'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'

import {apiUrl} from '../../lib/api'
import {formatChapterTime} from '../../lib/chapterTime'
import type {CollectionWords} from '../../lib/collectionWords'
import {faIcon} from '../../icons/faIcon'
import {EpisodeChaptersSchema} from '../../types/schemas/episode_chapters'
import ChapterTimeline from './ChapterTimeline'
import ChaptersDialog from './ChaptersDialog'
import './Chapters.css'

/** A list this long or shorter shows whole; a longer one shows its first chapters until the user asks for all. */
const SHOWN = 8

const chaptersKey = (episodeSlug: string) => ['episode', episodeSlug, 'chapters']

/** An episode's chapters: the ones set by hand in VODLoft, or else its Site's. */
export function useEpisodeChapters(episodeSlug: string | undefined) {
    return useQuery({
        queryKey: chaptersKey(episodeSlug ?? ''),
        enabled: !!episodeSlug,
        queryFn: async ({signal}) => {
            const response = await fetch(`${apiUrl()}/episodes/${encodeURIComponent(episodeSlug!)}/chapters`, {signal, credentials: 'include'})
            if (!response.ok) throw new Error('Could not load the chapters')
            return EpisodeChaptersSchema.parse(await response.json())
        },
    })
}

/** The Chapters section of an episode's page: its chapters on the video's timeline and as a list, and for someone who
 * manages the library, the chapter editor. */
export default function EpisodeChapters({episodeSlug, episodeTitle, otherSlugs, otherSeasons, canEdit, words}: {
    episodeSlug: string
    episodeTitle: string
    /** The episodes of the same video in the collection's other seasons, which share its chapters. */
    otherSlugs: string[]
    otherSeasons: string[]
    canEdit: boolean
    words: CollectionWords
}) {
    const queryClient = useQueryClient()
    const {data: view} = useEpisodeChapters(episodeSlug)
    const [editing, setEditing] = useState(false)
    const [all, setAll] = useState(false)
    if (!view) return null
    const editable = canEdit && view.editable
    // Without chapters there is nothing to show to someone who cannot add them.
    if (view.chapters.length === 0 && !editable) return null
    const long = view.duration >= 3600
    const shown = all ? view.chapters : view.chapters.slice(0, SHOWN)
    return (
        <section className="episode-chapters" aria-labelledby="episode-chapters-title">
            <div className="episode-chapters-head">
                <h2 id="episode-chapters-title">Chapters</h2>
                {editable && (
                    <button type="button" className="btn btn-small" onClick={() => setEditing(true)}>
                        <FontAwesomeIcon icon={faIcon('fass', view.chapters.length ? 'pen' : 'plus')} aria-hidden="true"/>
                        {view.chapters.length ? ' Edit chapters' : ' Add chapters'}
                    </button>
                )}
            </div>
            {view.chapters.length === 0 ? (
                <p className="episode-chapters-note">
                    {view.siteChapters === null
                        ? `VODLoft doesn't know of chapters for this ${words.episode.singular}.`
                        : `${view.siteName} has no chapters for this ${words.episode.singular}.`}
                </p>
            ) : (
                <>
                    {view.edited && (
                        <p className="episode-chapters-note">Set by hand in VODLoft, in place of {view.siteName}'s chapters.</p>
                    )}
                    <ChapterTimeline chapters={view.chapters} duration={view.duration}/>
                    <ol className="episode-chapters-list">
                        {shown.map((chapter, index) => (
                            <li key={index}>
                                <span className="episode-chapters-number" aria-hidden="true">{index + 1}</span>
                                <span className="episode-chapters-time">{formatChapterTime(chapter.start, {long})}</span>
                                <span className="episode-chapters-title">{chapter.title}</span>
                            </li>
                        ))}
                    </ol>
                    {view.chapters.length > SHOWN && (
                        <button type="button" className="episode-chapters-more" aria-expanded={all} onClick={() => setAll((open) => !open)}>
                            {all ? 'Show fewer' : `Show all ${view.chapters.length} chapters`}
                        </button>
                    )}
                </>
            )}
            {editable && (
                <ChaptersDialog
                    open={editing}
                    episodeSlug={episodeSlug}
                    episodeTitle={episodeTitle}
                    chapters={view}
                    otherSeasons={otherSeasons}
                    words={words}
                    onDismiss={() => setEditing(false)}
                    onSaved={(saved) => {
                        queryClient.setQueryData(chaptersKey(episodeSlug), saved)
                        for (const slug of otherSlugs) void queryClient.invalidateQueries({queryKey: chaptersKey(slug)})
                    }}
                />
            )}
        </section>
    )
}
