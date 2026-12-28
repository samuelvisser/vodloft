import {Link} from 'react-router-dom'
import {can} from '../../lib/access'
import type {SignInNeeded} from '../../lib/api'
import {siteSettingsLink} from '../../lib/siteSettingsLink'

/** Where to sign in on a Site that wants someone signed in: a button to its sign-in under Settings, or, for someone
 *  who can't sign in there, whom to ask. */
export default function SignInAction({signIn}: {signIn: SignInNeeded}) {
    return can('sources', 'manage') ? (
        <Link className="btn" to={siteSettingsLink(signIn.siteKey)}>Sign in on {signIn.siteName}</Link>
    ) : (
        <span>Ask an admin to sign in on {signIn.siteName} in VODLoft.</span>
    )
}
