import {Link} from 'react-router-dom'
import {can} from '../../lib/access'
import {ApiError} from '../../lib/api'
import {siteSettingsLink} from '../../lib/siteSettingsLink'
import './RequestError.css'

/** What went wrong with a request, such as looking up a link. A link its Site only shows to someone signed in there
 *  links to that Site's sign-in under Settings, or says whom to ask for someone who can't sign in there. */
export default function RequestError({error, className}: {error: Error, className?: string}) {
    const signIn = error instanceof ApiError ? error.signIn : null
    return (
        <div className={['form-error-card', 'request-error', className].filter(Boolean).join(' ')} role="alert">
            <p>{error.message}</p>
            {signIn && (can('sources', 'manage') ? (
                <Link className="btn" to={siteSettingsLink(signIn.siteKey)}>
                    Sign in on {signIn.siteName}
                </Link>
            ) : (
                <p>Ask an admin to sign in on {signIn.siteName} in VODLoft.</p>
            ))}
        </div>
    )
}
