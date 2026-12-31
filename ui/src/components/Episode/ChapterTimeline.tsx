import {formatChapterTime} from '../../lib/chapterTime'
import './Chapters.css'

/** A video's chapters on its timeline, one numbered stretch each, as the episode page and the chapter editor show
 * them. ``onPick`` makes each stretch a button, such as to go to that chapter's row. */
export default function ChapterTimeline({chapters, duration, onPick}: {
    chapters: {title: string, start: number}[]
    duration: number
    onPick?: (index: number) => void
}) {
    const length = Math.max(duration, ...chapters.map((chapter) => chapter.start + 1), 1)
    const long = length >= 3600
    if (chapters.length === 0) return null
    return (
        <div className="chapter-timeline" role={onPick ? 'group' : 'img'}
             aria-label={`${chapters.length === 1 ? '1 chapter' : `${chapters.length} chapters`} on a timeline of ${formatChapterTime(length, {long})}`}>
            {chapters.map((chapter, index) => {
                const end = index + 1 < chapters.length ? chapters[index + 1].start : length
                const style = {left: `${(chapter.start / length) * 100}%`, width: `${(Math.max(end - chapter.start, 0) / length) * 100}%`}
                const label = `${index + 1}. ${chapter.title || 'Untitled'}, from ${formatChapterTime(chapter.start, {long})}`
                return onPick ? (
                    <button key={index} type="button" className="chapter-timeline-part" style={style} title={label}
                            aria-label={`Go to chapter ${label}`} onClick={() => onPick(index)}>
                        <span aria-hidden="true">{index + 1}</span>
                    </button>
                ) : (
                    <span key={index} className="chapter-timeline-part" style={style} title={label}>
                        <span aria-hidden="true">{index + 1}</span>
                    </span>
                )
            })}
        </div>
    )
}
