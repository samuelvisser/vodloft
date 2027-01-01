import {Link} from 'react-router-dom'
import {z} from 'zod'
import {can} from '../../lib/access'
import type {SignInNeeded} from '../../lib/api'
import {siteSettingsLink} from '../../lib/siteSettingsLink'

/** The Site to sign in on that a toast or a state on Home carries in its data, when signing in is what it needs. */
export const SignInData = z.object({siteKey: z.string(), siteName: z.string()})

/** Where to sign in on a Site that wants someone signed in: a button to its sign-in under Settings, or, for someone
 *  who can't sign in there, whom to ask. A toast is shown outside the router, so it passes ``go``, which opens the
 *  sign-in (and closes the toast) in place of a link. */
export default function SignInAction({signIn, primary = false, go}: {
    signIn: SignInNeeded
    primary?: boolean
    go?: (to: string) => void
}) {
    if (!can('sources', 'manage')) return <span>Ask an admin to sign in on {signIn.siteName} in VODLoft.</span>
    const className = primary ? 'btn btn-primary' : 'btn'
    const to = siteSettingsLink(signIn.siteKey)
    const label = `Sign in on ${signIn.siteName}`
    return go
        ? <button type="button" className={className} onClick={() => go(to)}>{label}</button>
        : <Link className={className} to={to}>{label}</Link>
}
