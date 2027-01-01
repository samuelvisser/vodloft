import {useEffect, useRef} from 'react'
import {useNavigate} from 'react-router-dom'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {faIcon} from '../../icons/faIcon'
import {toast} from '../../lib/toast'
import {apiUrl} from '../../lib/api'
import {useFrontendPuller} from '../../lib/puller'
import FilesRefusedToast from './FilesRefusedToast'
import SignInAction, {SignInData} from '../common/SignInAction'
import {quickDownloadFileUrl, quickDownloadToastId} from '../../lib/quickDownloads'
import {FileAccess} from '../../types/schemas/file_access'
import type {ToastRead} from '../../types/schemas/puller'

async function markSeen(ids: number[]): Promise<void> {
  const response = await fetch(`${apiUrl()}/pull/toasts/seen`, {
    method: 'POST',
    credentials: 'include',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ids}),
  })
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
}

function dataString(item: ToastRead, key: string): string | undefined {
  const value = item.data[key]
  return typeof value === 'string' && value ? value : undefined
}

function Text({item}: {item: ToastRead}) {
  return (
    <span className="toast-text">
      <span>{item.title}</span>
      {item.body && <span className="toast-text__body">{item.body}</span>}
    </span>
  )
}

/** What the action changed, one line each, as the backend lists them; empty when it changed nothing. */
function changes(item: ToastRead): string[] {
  const value = item.data.changes
  return Array.isArray(value) ? value.filter((line): line is string => typeof line === 'string' && line !== '') : []
}

function Changes({lines}: {lines: string[]}) {
  return (
    <ul className="toast-changes">
      {lines.map((line, index) => <li key={index}>{line}</li>)}
    </ul>
  )
}

/** How long a toast that lists changes stays up, so they can be read. */
const CHANGES_SHOWN_FOR = 10_000

function CloseButton({onClose}: {onClose: () => void}) {
  return (
    <button type="button" className="toast-close" aria-label="Close" title="Close" onClick={onClose}>
      <FontAwesomeIcon icon={faIcon('fass', 'xmark')} aria-hidden="true"/>
    </button>
  )
}

/**
 * Shows the toasts the backend keeps for the signed-in person: how an action they started ended, a Quick download
 * that is ready, an import whose file scans are done. The first page that shows one marks it seen, so no other tab
 * or device shows it again. Plain feedback on a click ("Saved") stays with the page that made it.
 */
export default function Toasts() {
  const navigate = useNavigate()
  const shown = useRef(new Set<number>())
  const repeats = useRef(new Map<string, Repeat>())
  const {data} = useFrontendPuller()
  const toasts = data?.toasts

  useEffect(() => {
    const fresh = (toasts ?? []).filter((item) => !shown.current.has(item.id))
    if (fresh.length === 0) return
    for (const item of fresh) {
      shown.current.add(item.id)
      show(item, navigate, repeats.current)
    }
    void markSeen(fresh.map((item) => item.id)).catch(() => {
      // Another page may show them again; that is better than never showing them.
    })
  }, [toasts, navigate])

  return null
}

/** A toast that said the same as one shown a moment ago: how often it has, and when it last did. */
type Repeat = {count: number, at: number}

/** How long after a toast the same words count as said again, rather than as news of their own. */
const REPEATS_WITHIN = 60_000

/**
 * The words of a plain toast, with how often they were said in a row: the same outcome told many times over, such as
 * a page opened after a busy hour, is one toast that counts them, never a stack of copies. Also its id, which is the
 * same for the same words, so a later one updates the toast that is up.
 */
function counted(text: string, kind: string, repeats: Map<string, Repeat>): {text: string, id: string} {
  const key = `${kind}:${text}`
  const now = Date.now()
  const last = repeats.get(key)
  const count = last && now - last.at < REPEATS_WITHIN ? last.count + 1 : 1
  repeats.set(key, {count, at: now})
  return {text: count > 1 ? `${text} (${count}×)` : text, id: `toast-said-${key}`}
}

function show(item: ToastRead, navigate: (to: string) => void, repeats: Map<string, Repeat>) {
  const quickId = dataString(item, 'quickDownloadId')
  if (item.kind === 'quick_download_finished' && quickId) {
    // Long enough to come back to the tab and press it; a Quick download saved elsewhere closes it.
    toast.success((t) => (
      <span className="toast-with-action">
        <Text item={item}/>
        <a className="btn btn-primary" href={quickDownloadFileUrl(quickId)} download={dataString(item, 'fileName')}
           onClick={() => toast.dismiss(t.id)}>
          Download
        </a>
        <CloseButton onClose={() => toast.dismiss(t.id)}/>
      </span>
    ), {id: quickDownloadToastId(quickId), duration: 60_000})
    return
  }
  if (item.kind === 'import_scans_done') {
    toast((t) => (
      <span className="toast-with-action toast-with-action--stacked">
        <Text item={item}/>
        <span className="toast-with-action__buttons">
          <button type="button" className="btn btn-primary" onClick={() => {
            toast.dismiss(t.id)
            if (item.url) navigate(item.url)
          }}>Review matches</button>
          <button type="button" className="btn" onClick={() => toast.dismiss(t.id)}>Close</button>
        </span>
      </span>
    ), {id: `toast-${item.id}`, duration: Infinity})
    return
  }
  const changed = changes(item)
  const access = FileAccess.safeParse(item.data.fileAccess).data
  if (access) {
    // The steps that help are in it, so it stays until it is closed.
    toast.error((t) => (
      <FilesRefusedToast access={access} onClose={() => toast.dismiss(t.id)}>
        <span className="toast-text">
          <span>{item.title}</span>
          {changed.length > 0 && <Changes lines={changed}/>}
        </span>
      </FilesRefusedToast>
    ), {id: `toast-${item.id}`, duration: Infinity})
    return
  }
  const signIn = SignInData.safeParse(item.data.signIn).data
  if (signIn) {
    // Nothing helps until someone signs in on the Site, so it stays until it is closed or the button is pressed.
    toast.error((t) => (
      <span className="toast-with-action toast-with-action--stacked">
        <Text item={item}/>
        <span className="toast-with-action__buttons">
          <SignInAction signIn={signIn} primary go={(to) => {
            toast.dismiss(t.id)
            navigate(to)
          }}/>
          <button type="button" className="btn" onClick={() => toast.dismiss(t.id)}>Close</button>
        </span>
      </span>
    ), {id: `toast-${item.id}`, duration: Infinity})
    return
  }
  if (changed.length > 0) {
    const content = (
      <span className="toast-text">
        <span>{item.title}</span>
        <Changes lines={changed}/>
      </span>
    )
    // Only a finished action lists what it changed.
    toast.success(content, {id: `toast-${item.id}`, duration: CHANGES_SHOWN_FOR})
    return
  }
  const said = item.body ? `${item.title}${/[.!?:]$/.test(item.title) ? '' : '.'} ${item.body}` : item.title
  const {text, id} = counted(said, `${item.kind}:${item.severity}:${String(item.data.outcome ?? '')}`, repeats)
  if (item.severity === 'problem') {
    toast.error(text, {id})
  } else if (item.data.outcome === 'partial' || item.data.outcome === 'canceled') {
    toast(text, {id})
  } else if (item.kind === 'operation_finished') {
    toast.success(text, {id})
  } else {
    toast(text, {id})
  }
}
