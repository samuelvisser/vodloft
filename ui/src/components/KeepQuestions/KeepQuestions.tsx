import {useState} from 'react'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {useQueryClient} from '@tanstack/react-query'
import {Link} from 'react-router-dom'
import {z} from 'zod'

import {faIcon} from '../../icons/faIcon'
import {can} from '../../lib/access'
import {apiJson} from '../../lib/api'
import type {CollectionWords} from '../../lib/collectionWords'
import {useAttention} from '../../lib/queries'
import type {AttentionRead} from '../../types/schemas/attention'
import Notice from '../common/Notice'

const AnsweredSchema = z.object({answered: z.number()})
const KeepQuestionData = z.object({
    episodeId: z.number(), site: z.string(), profiles: z.array(z.string()),
    /** site: the Site no longer has it; list: the creator took it out of a playlist; copy: a second copy of a video
     *  the collection keeps elsewhere; collection: it no longer belongs in its collection. */
    reason: z.enum(['site', 'list', 'copy', 'collection']),
    leftList: z.string().nullable(), alsoIn: z.string().nullable(),
})
/** How many questions Needs attention lists before the rest wait behind Show more. */
const SHOWN = 10

/** Answers keep questions: which episodes are being answered, and the last answer that failed. */
function useKeepAnswer() {
    const queryClient = useQueryClient()
    const [busy, setBusy] = useState<number[] | null>(null)
    const [error, setError] = useState<string | null>(null)
    const answer = async (episodeIds: number[], keep: boolean) => {
        setBusy(episodeIds)
        setError(null)
        try {
            await apiJson('/media-downloads/keep-questions/answer', AnsweredSchema.parse, {
                method: 'POST',
                json: {episodeIds, keep},
            })
            await queryClient.invalidateQueries({queryKey: ['attention']})
            void queryClient.invalidateQueries({queryKey: ['mediaDownloads']})
            void queryClient.invalidateQueries({queryKey: ['mediaDownloadsView']})
        } catch (failure) {
            setError(failure instanceof Error ? failure.message : 'Could not save the answer')
            // The question may be out of date: show what still waits.
            void queryClient.invalidateQueries({queryKey: ['attention']})
        } finally {
            setBusy(null)
        }
    }
    return {busy, error, answer}
}

/**
 * What Home says about its keep questions: the question with its explanation, and the few words of Home's banner. They
 * name the Site when every download is from the same one, and say whether the downloads left their Site, their
 * collection, or some of each.
 */
export function keepQuestionWords(questions: AttentionRead[]): {title: string, explanation: string, summary: string} {
    const episodes = questions.map((question) => KeepQuestionData.parse(question.data))
    const one = episodes.length === 1
    // The Site by its name when every episode is from the same one.
    const sites = new Set(episodes.map((episode) => episode.site))
    const site = sites.size === 1 ? episodes[0].site : null
    // Several Sites are named as such; one episode always has one.
    const siteName = site ?? (one ? 'its Site' : 'their Sites')
    const has = one || site ? 'has' : 'have'
    const gone = episodes.filter((episode) => episode.reason === 'site').length
    const them = one ? 'it' : 'them'
    const downloads = one ? 'a download' : `${episodes.length} downloads`
    const counted = `${episodes.length} download${one ? '' : 's'}`
    if (gone === episodes.length) {
        return {
            title: `Keep ${downloads} ${siteName} no longer ${has}?`,
            explanation: `Removed from ${siteName} after VODLoft downloaded ${them}, so your copy may be the last one. `
                + `VODLoft won't delete ${them} until you answer. As usual lets the Download Profile decide, as for any `
                + 'other download.',
            summary: `${counted} ${siteName} no longer ${has}`,
        }
    }
    if (gone === 0) {
        const collections = one ? 'its collection' : 'their collections'
        return {
            title: `Keep ${downloads} that left ${collections}?`,
            explanation: `${siteName} still ${has} ${them}, but ${one ? 'it' : 'they'} no longer `
                + `${one ? 'belongs' : 'belong'} in ${collections}. VODLoft won't delete ${them} until you answer. As `
                + `usual lets ${them} leave, files and all.`,
            summary: `${counted} that left ${collections}`,
        }
    }
    return {
        title: `Keep ${downloads} that left ${siteName} or their collections?`,
        explanation: `Some were removed from ${siteName} after VODLoft downloaded them, so your copy may be the last `
            + `one; the others no longer belong in their collections. VODLoft won't delete them until you answer. As `
            + 'usual lets the Download Profile decide about the first, and lets the others leave, files and all.',
        summary: `${counted} that left ${siteName} or their collections`,
    }
}

/**
 * Asks in Needs attention whether to keep downloads whose episode its Site no longer has: one question per episode.
 *
 * The question stays until someone answers it, and retention leaves those downloads alone until then. Each episode's
 * row opens its episode page, the whole card when it asks about one episode; only the buttons answer.
 */
export default function KeepQuestions({questions}: {questions: AttentionRead[]}) {
    const {busy, error, answer} = useKeepAnswer()
    const [showAll, setShowAll] = useState(false)
    const mayAnswer = can('managed_downloads', 'manage')
    if (!questions.length) return null
    const episodes = questions.map((question) => ({question, ...KeepQuestionData.parse(question.data)}))

    const isBusy = (episodeId: number) => busy?.includes(episodeId) ?? false
    const allIds = episodes.map((episode) => episode.episodeId)
    const one = episodes.length === 1
    const {title, explanation} = keepQuestionWords(questions)
    const shown = showAll ? episodes : episodes.slice(0, SHOWN)
    const hidden = episodes.length - shown.length

    return (
        <section className={`keep-questions${one ? ' is-single' : ''}`} aria-labelledby="keep-questions-title">
            <div className="keep-questions-header">
                <FontAwesomeIcon icon={faIcon('fass', 'thumbtack')}/>
                <div>
                    <h3 id="keep-questions-title">{title}</h3>
                    <p>{explanation}</p>
                </div>
            </div>
            {error && <div className="form-error-card" role="alert">{error}</div>}
            <ul className="keep-questions-list">
                {shown.map(({question, episodeId, profiles}) => (
                    <li key={question.id}>
                        <span className="keep-question-copy">
                            {question.url ? <Link to={question.url}><strong>{question.title}</strong></Link> : <strong>{question.title}</strong>}
                            <small>{question.body} Downloaded to {profiles.join(', ')}.</small>
                        </span>
                        {mayAnswer && (
                            <span className="keep-question-actions">
                                <button
                                    type="button" className="btn btn-primary" disabled={busy !== null}
                                    aria-label={`Keep ${question.title}`}
                                    onClick={() => void answer([episodeId], true)}
                                >
                                    {isBusy(episodeId) ? 'Saving…' : 'Keep'}
                                </button>
                                <button
                                    type="button" className="btn btn-secondary" disabled={busy !== null}
                                    aria-label={`${question.title} as usual`}
                                    onClick={() => void answer([episodeId], false)}
                                >
                                    As usual
                                </button>
                            </span>
                        )}
                    </li>
                ))}
            </ul>
            {episodes.length > SHOWN && (
                <button type="button" className="btn btn-secondary keep-questions-more" onClick={() => setShowAll(!showAll)}>
                    {showAll ? 'Show less' : `Show ${hidden} more`}
                </button>
            )}
            {mayAnswer && !one && (
                <div className="keep-questions-all">
                    <button type="button" className="btn btn-primary" disabled={busy !== null} onClick={() => void answer(allIds, true)}>
                        Keep all
                    </button>
                    <button type="button" className="btn btn-secondary" disabled={busy !== null} onClick={() => void answer(allIds, false)}>
                        All as usual
                    </button>
                </div>
            )}
        </section>
    )
}

/**
 * Asks on an episode's page whether to keep its downloads, while its Site no longer has it and Needs attention asks
 * the same: answering here answers there.
 */
export function KeepQuestionNotice({episodeId, words}: {episodeId: number, words: CollectionWords}) {
    const {data: states} = useAttention()
    const {busy, error, answer} = useKeepAnswer()
    const question = states?.find((state) => (
        state.kind === 'keep_question' && KeepQuestionData.parse(state.data).episodeId === episodeId
    ))
    if (!question) return null
    const {site, reason: why, leftList, alsoIn, profiles} = KeepQuestionData.parse(question.data)
    const episode = words.episode.singular
    const reasons = {
        site: `${site} no longer has this ${episode}, so your download may be the last copy.`,
        list: `The creator took this ${episode} out of ${leftList} after VODLoft downloaded it.`,
        copy: `This is a second copy: the collection keeps this ${episode} in ${alsoIn}.`,
        collection: `This ${episode} no longer belongs in this collection.`,
    }
    const reason = reasons[why]
    const otherwise = why === 'site'
        ? 'As usual lets the Download Profile decide, as for any other download.'
        : 'As usual lets it leave this collection.'
    return (
        <>
            <Notice
                icon={faIcon('fass', 'thumbtack')}
                className="keep-notice"
                action={can('managed_downloads', 'manage') && (
                    <span className="keep-question-actions">
                        <button type="button" className="btn btn-primary" disabled={busy !== null} onClick={() => void answer([episodeId], true)}>
                            {busy ? 'Saving…' : 'Keep'}
                        </button>
                        <button type="button" className="btn btn-secondary" disabled={busy !== null} onClick={() => void answer([episodeId], false)}>
                            As usual
                        </button>
                    </span>
                )}
            >
                <strong>Keep your download?</strong> {reason} VODLoft won't delete it from {profiles.join(', ')} until you
                answer. {otherwise}
            </Notice>
            {error && <div className="form-error-card" role="alert">{error}</div>}
        </>
    )
}
