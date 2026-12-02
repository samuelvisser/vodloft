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
    episodeId: z.number(), site: z.string(), leftList: z.string().nullable(), profiles: z.array(z.string()),
})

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
        } finally {
            setBusy(null)
        }
    }
    return {busy, error, answer}
}

/**
 * Asks in Needs attention whether to keep downloads whose episode its Site no longer has: one question per episode.
 *
 * The question stays until someone answers it, and retention leaves those downloads alone until then. Each episode's
 * row opens its episode page, the whole card when it asks about one episode; only the buttons answer.
 */
export default function KeepQuestions({questions}: {questions: AttentionRead[]}) {
    const {busy, error, answer} = useKeepAnswer()
    const mayAnswer = can('managed_downloads', 'manage')
    if (!questions.length) return null
    const episodes = questions.map((question) => ({question, ...KeepQuestionData.parse(question.data)}))

    const isBusy = (episodeId: number) => busy?.includes(episodeId) ?? false
    const allIds = episodes.map((episode) => episode.episodeId)
    const one = episodes.length === 1

    return (
        <section className={`keep-questions${one ? ' is-single' : ''}`} aria-labelledby="keep-questions-title">
            <div className="keep-questions-header">
                <FontAwesomeIcon icon={faIcon('fass', 'thumbtack')}/>
                <div>
                    <h3 id="keep-questions-title">
                        {one ? 'Keep a download its Site no longer has?' : `Keep ${episodes.length} downloads their Site no longer has?`}
                    </h3>
                    <p>
                        Removed from {one ? 'its Site' : 'their Site'}, or from the playlist {one ? 'it' : 'they'} came
                        from, after VODLoft downloaded {one ? 'it' : 'them'}, so your copy may be the last one. VODLoft
                        won't delete {one ? 'it' : 'them'} until you answer. Don't keep lets the Download Profile handle
                        {one ? ' it' : ' them'} as usual; a video that left its playlist leaves its collection instead.
                    </p>
                </div>
            </div>
            {error && <div className="form-error-card" role="alert">{error}</div>}
            <ul className="keep-questions-list">
                {episodes.map(({question, episodeId, profiles}) => (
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
                                    aria-label={`Don't keep ${question.title}`}
                                    onClick={() => void answer([episodeId], false)}
                                >
                                    Don't keep
                                </button>
                            </span>
                        )}
                    </li>
                ))}
            </ul>
            {mayAnswer && !one && (
                <div className="keep-questions-all">
                    <button type="button" className="btn btn-primary" disabled={busy !== null} onClick={() => void answer(allIds, true)}>
                        Keep all
                    </button>
                    <button type="button" className="btn btn-secondary" disabled={busy !== null} onClick={() => void answer(allIds, false)}>
                        Don't keep any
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
    const {site, leftList, profiles} = KeepQuestionData.parse(question.data)
    const episode = words.episode.singular
    const reason = leftList
        ? `The creator took this ${episode} out of ${leftList} after VODLoft downloaded it.`
        : `${site} no longer has this ${episode}, so your download may be the last copy.`
    const otherwise = leftList
        ? 'Don\'t keep lets it leave this collection.'
        : 'Don\'t keep lets the Download Profile handle it as usual.'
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
                            Don't keep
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
