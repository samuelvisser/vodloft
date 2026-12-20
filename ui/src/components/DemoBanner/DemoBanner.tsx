import {useEffect, useState} from 'react'
import {faIcon} from '../../icons/faIcon'
import {publicAddress} from '../../lib/api'
import {getPublicConfig} from '../../lib/publicConfig'
import Notice from '../common/Notice'
import './DemoBanner.css'

/** How long after the reset the page waits before it asks whether the demo is back: the old one may still answer. */
const RESET_GRACE_MS = 15_000
const POLL_MS = 5_000

function untilReset(nextReset: Date, now: number): string {
  const minutes = Math.ceil((nextReset.getTime() - now) / 60_000)
  if (minutes <= 1) return 'in a minute'
  return `in ${minutes} minutes`
}

/** Says that this VODLoft is the public demo, and when it starts over; opens the page again once it has. */
export default function DemoBanner() {
  const nextReset = getPublicConfig()?.demo?.nextReset
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    if (!nextReset) return
    const timer = window.setInterval(() => setNow(Date.now()), 15_000)
    return () => window.clearInterval(timer)
  }, [nextReset])

  const resetting = nextReset !== undefined && now >= nextReset.getTime()

  useEffect(() => {
    if (!nextReset || !resetting) return
    let timer: number | undefined
    const poll = async () => {
      try {
        const response = await fetch(publicAddress('/api/health'), {cache: 'no-store'})
        if (response.ok) {
          window.location.reload()
          return
        }
      } catch {
        // Not back yet.
      }
      timer = window.setTimeout(poll, POLL_MS)
    }
    timer = window.setTimeout(poll, Math.max(0, nextReset.getTime() + RESET_GRACE_MS - Date.now()))
    return () => window.clearTimeout(timer)
  }, [nextReset, resetting])

  if (!nextReset) return null

  return (
    <Notice icon={faIcon('fass', 'flask')} className="demo-notice">
      {resetting ? (
        <>This is the VODLoft demo, and it is starting over. This page opens again by itself in a moment.</>
      ) : (
        <>
          This is the VODLoft demo. Try anything you like: nothing is really downloaded, every download is a short
          test video. Everything you change is undone when the demo starts over, {untilReset(nextReset, now)}.
        </>
      )}
    </Notice>
  )
}
