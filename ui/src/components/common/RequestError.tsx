import {ApiError} from '../../lib/api'
import SignInAction from './SignInAction'
import './RequestError.css'

/** What went wrong with a request, such as looking up a link. A link its Site only shows to someone signed in there
 *  says where to sign in. */
export default function RequestError({error, className}: {error: Error, className?: string}) {
    const signIn = error instanceof ApiError ? error.signIn : null
    return (
        <div className={['form-error-card', 'request-error', className].filter(Boolean).join(' ')} role="alert">
            <p>{error.message}</p>
            {signIn && <SignInAction signIn={signIn}/>}
        </div>
    )
}
