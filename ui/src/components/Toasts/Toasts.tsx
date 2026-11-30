import {useEffect, useRef} from 'react'
import {useNavigate} from 'react-router-dom'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {faIcon} from '../../icons/faIcon'
import {toast} from '../../lib/toast'
import {apiUrl} from '../../lib/api'
import {useFrontendPuller} from '../../lib/puller'
import {quickDownloadFileUrl, quickDownloadToastId} from '../../lib/quickDownloads'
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
  const {data} = useFrontendPuller()
  const toasts = data?.toasts

  useEffect(() => {
    const fresh = (toasts ?? []).filter((item) => !shown.current.has(item.id))
    if (fresh.length === 0) return
    for (const item of fresh) {
      shown.current.add(item.id)
      show(item, navigate)
    }
    void markSeen(fresh.map((item) => item.id)).catch(() => {
      // Another page may show them again; that is better than never showing them.
    })
  }, [toasts, navigate])

  return null
}

function show(item: ToastRead, navigate: (to: string) => void) {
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
  const text = item.body ? `${item.title}${/[.!?:]$/.test(item.title) ? '' : '.'} ${item.body}` : item.title
  if (item.severity === 'problem') {
    toast.error(text, {id: `toast-${item.id}`})
  } else if (item.data.outcome === 'partial' || item.data.outcome === 'canceled') {
    toast(text, {id: `toast-${item.id}`})
  } else if (item.kind === 'operation_finished') {
    toast.success(text, {id: `toast-${item.id}`})
  } else {
    toast(text, {id: `toast-${item.id}`})
  }
}
