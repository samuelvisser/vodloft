import {useState} from 'react'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {useQueryClient} from '@tanstack/react-query'
import {Link, useNavigate} from 'react-router-dom'
import {z} from 'zod'

import {FileAccessInstructions} from '../common/FileAccessInstructions'
import SignInAction, {SignInData} from '../common/SignInAction'
import {faIcon} from '../../icons/faIcon'
import {can} from '../../lib/access'
import {groupCreatorSuggestion, putOffAttention, setHealthCheck} from '../../lib/queries'
import {toast} from '../../lib/toast'
import {FileAccess} from '../../types/schemas/file_access'
import type {AttentionRead, Severity} from '../../types/schemas/attention'

type AlertLevel = 'error' | 'info'

/** The class of a message on Home of the level: an error, or info. */
export function alertClass(level: AlertLevel) {
    return `operation-alert operation-alert--${level}`
}

// Only a Problem looks like one: a choice VODLoft waits for is blue, as the keep question is, since nothing went wrong.
const SEVERITY_LEVELS: Record<Severity, AlertLevel> = {problem: 'error', needs_you: 'info', tip: 'info', news: 'info'}

/** What a state's card links to, by kind, where that says more than Fix or View. */
function linkFor(state: AttentionRead) {
    switch (state.kind) {
        case 'moves_waiting':
            return {icon: faIcon('fass', 'arrow-right-arrow-left'), action: 'Move'}
        case 'new_lists_found':
            return {icon: faIcon('fass', 'list'), action: 'Choose'}
        case 'no_local_media_profile':
            return {icon: faIcon('fass', 'folder-plus'), action: 'Fix'}
        default:
            return state.severity === 'problem'
                ? {icon: faIcon('fass', 'triangle-exclamation'), action: 'Fix'}
                : {icon: faIcon('fass', 'circle-info'), action: 'View'}
    }
}

/** One open state on Home, such as a destination that keeps failing, styled by how much it asks of the user. */
export function AttentionAlert({state}: {state: AttentionRead}) {
    const level = SEVERITY_LEVELS[state.severity]
    const {icon, action} = linkFor(state)
    const content = (
        <>
            <FontAwesomeIcon icon={icon}/>
            <span><strong>{state.title}</strong>{state.body && <small>{state.body}</small>}</span>
        </>
    )
    const signIn = SignInData.safeParse(state.data.signIn).data
    if (signIn) {
        // A button can't sit inside the link, so the card holds both: signing in is the fix, the link shows more.
        return (
            <div className={`${alertClass(level)} health-suggestion`}>
                <FontAwesomeIcon icon={icon}/>
                <span>
                    <strong>{state.title}</strong>
                    {state.body && <small className="health-suggestion-detail">{state.body}</small>}
                    <span className="health-suggestion-actions">
                        <SignInAction signIn={signIn} primary/>
                        {state.url && <Link className="btn btn-secondary" to={state.url}>View</Link>}
                    </span>
                </span>
            </div>
        )
    }
    if (!state.url) return <div className={alertClass(level)}>{content}</div>
    return <Link className={alertClass(level)} to={state.url}>{content}<span>{action}</span></Link>
}

const CreatorSuggestionData = z.object({siteKey: z.string(), ref: z.string(), creator: z.string()})

/** Answers a state on Home: what is being done, what went wrong, and ``run`` to do it and look again at what needs
 *  attention. */
function useAnswer() {
    const queryClient = useQueryClient()
    const [busy, setBusy] = useState<string | null>(null)
    const [error, setError] = useState<string | null>(null)

    const run = async (action: string, work: () => Promise<unknown>, after?: () => void) => {
        setBusy(action)
        setError(null)
        try {
            await work()
            await Promise.all([
                queryClient.invalidateQueries({queryKey: ['attention']}),
                queryClient.invalidateQueries({queryKey: ['collectionHealth', 'checks']}),
                queryClient.invalidateQueries({queryKey: ['collections']}),
                queryClient.invalidateQueries({queryKey: ['creators']}),
            ])
            after?.()
        } catch (failure) {
            setError(failure instanceof Error ? failure.message : String(failure))
        } finally {
            setBusy(null)
        }
    }
    return {busy, error, run}
}

function PutOffButtons({state, busy, run}: {state: AttentionRead} & Pick<ReturnType<typeof useAnswer>, 'busy' | 'run'>) {
    return (
        <>
            <button type="button" className="btn btn-secondary" disabled={busy !== null}
                onClick={() => run('later', () => putOffAttention(state.id, 'later'))}>
                Later
            </button>
            <button type="button" className="btn btn-secondary" disabled={busy !== null}
                onClick={() => run('dismiss', () => putOffAttention(state.id, 'dismiss'))}>
                Dismiss
            </button>
        </>
    )
}

/** Files VODLoft may not change, with the steps that give it access: a problem for its own downloads, a tip for
 *  adopted files. */
export function FileAccessCard({state}: {state: AttentionRead}) {
    const {busy, error, run} = useAnswer()
    return (
        <div className={`${alertClass(SEVERITY_LEVELS[state.severity])} health-suggestion`}>
            <FontAwesomeIcon icon={linkFor(state).icon}/>
            <span>
                <strong>{state.title}</strong>
                <small className="health-suggestion-detail">{state.body}</small>
                <FileAccessInstructions access={FileAccess.parse(state.data.access)}/>
                {error && <small className="form-error" role="alert">{error}</small>}
                {state.mayPutOff && (
                    <span className="health-suggestion-actions"><PutOffButtons state={state} busy={busy} run={run}/></span>
                )}
            </span>
        </div>
    )
}

/** Suggests grouping several collections of one creator under the creator, to keep the Library tidy. */
export function CreatorSuggestionCard({state}: {state: AttentionRead}) {
    const navigate = useNavigate()
    const {busy, error, run} = useAnswer()
    const mayAnswer = can('library', 'manage')
    const suggestion = CreatorSuggestionData.parse(state.data)

    const group = () => run('group', async () => {
        const slug = await groupCreatorSuggestion(suggestion.siteKey, suggestion.ref)
        toast(`${suggestion.creator}'s collections are grouped now`)
        navigate(`/creator/${encodeURIComponent(slug)}`)
    })

    return (
        <div className={`${alertClass('info')} health-suggestion`}>
            <FontAwesomeIcon icon={faIcon('fass', 'users')}/>
            <span>
                <strong>{state.title}</strong>
                <small className="health-suggestion-detail">{state.body}</small>
                {error && <small className="form-error" role="alert">{error}</small>}
                {mayAnswer && (
                    <span className="health-suggestion-actions">
                        <button type="button" className="btn btn-primary" disabled={busy !== null} onClick={group}>
                            {busy === 'group' ? 'Grouping…' : 'Group'}
                        </button>
                        <PutOffButtons state={state} busy={busy} run={run}/>
                        <button type="button" className="health-suggestion-never" disabled={busy !== null}
                            onClick={() => run('never', () => setHealthCheck('creators', false), () => toast(
                                'VODLoft no longer suggests grouping creators. Turn it on again under Settings › Automation.',
                            ))}>
                            Never suggest grouping creators
                        </button>
                    </span>
                )}
            </span>
        </div>
    )
}
