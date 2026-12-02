import {useState} from 'react'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {useQueryClient} from '@tanstack/react-query'
import {Link, useNavigate} from 'react-router-dom'
import {z} from 'zod'

import {faIcon} from '../../icons/faIcon'
import {can} from '../../lib/access'
import {groupCreatorSuggestion, putOffAttention, setHealthCheck} from '../../lib/queries'
import {toast} from '../../lib/toast'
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
    if (!state.url) return <div className={alertClass(level)}>{content}</div>
    return <Link className={alertClass(level)} to={state.url}>{content}<span>{action}</span></Link>
}

const CreatorSuggestionData = z.object({siteKey: z.string(), ref: z.string(), creator: z.string()})

/** Suggests grouping several collections of one creator under the creator, to keep the Library tidy. */
export function CreatorSuggestionCard({state}: {state: AttentionRead}) {
    const queryClient = useQueryClient()
    const navigate = useNavigate()
    const [busy, setBusy] = useState<string | null>(null)
    const [error, setError] = useState<string | null>(null)
    const mayAnswer = can('library', 'manage')
    const suggestion = CreatorSuggestionData.parse(state.data)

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
                        <button type="button" className="btn btn-secondary" disabled={busy !== null}
                            onClick={() => run('later', () => putOffAttention(state.id, 'later'))}>
                            Later
                        </button>
                        <button type="button" className="btn btn-secondary" disabled={busy !== null}
                            onClick={() => run('dismiss', () => putOffAttention(state.id, 'dismiss'))}>
                            Dismiss
                        </button>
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
