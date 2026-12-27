import {useState} from 'react'
import {apiUrl} from '../../lib/api'
import {getPublicConfig} from '../../lib/publicConfig'
import {errorMessage, singleSignOnError, singleSignOnStartUrl} from '../../lib/users'
import toast from '../../lib/toast'

/** Your account: linking the signed-in user to the single sign-on provider, or stopping it. */
export default function SingleSignOnCard({linkedAs, hasPassword}: {linkedAs: string | null, hasPassword: boolean}) {
    const provider = getPublicConfig()?.userAccounts?.singleSignOn ?? null
    const [busy, setBusy] = useState(false)
    // The backend sends the browser back here with ?sso=linked or ?ssoError=<code>.
    const [outcome] = useState(() => {
        const params = new URLSearchParams(window.location.search)
        const result = params.get('sso') === 'linked'
            ? {ok: true, message: 'Your account is linked. You can now sign in through single sign-on.'}
            : params.has('ssoError') ? {ok: false, message: singleSignOnError(params.get('ssoError')) ?? ''} : null
        if (result) window.history.replaceState(null, '', window.location.pathname)
        return result
    })

    if (!provider && !linkedAs) return null

    const unlink = async () => {
        setBusy(true)
        try {
            const response = await fetch(apiUrl('/auth/oidc/link'), {method: 'DELETE', credentials: 'include'})
            if (!response.ok) throw new Error(await errorMessage(response))
            // Who this person is linked to comes with the page's access, so load it again.
            window.location.reload()
        } catch (error) {
            toast.error((error as Error).message)
            setBusy(false)
        }
    }

    return (
        <div className="account-card">
            <h2>Single sign-on</h2>
            {outcome && <p role={outcome.ok ? 'status' : 'alert'} className={outcome.ok ? undefined : 'error'}>{outcome.message}</p>}
            {linkedAs ? (
                <>
                    <p>You sign in through single sign-on as <b>{linkedAs}</b>.</p>
                    {hasPassword
                        ? <button type="button" className="btn" disabled={busy} onClick={() => void unlink()}>Unlink</button>
                        : <p>You have no password of your own, so this is how you sign in.</p>}
                </>
            ) : provider ? (
                <>
                    <p>Link your account to sign in with the same account you use for your other apps.</p>
                    <a className="btn btn-primary" href={singleSignOnStartUrl(true)}>{provider.label.replace(/^Sign in with/, 'Link to')}</a>
                </>
            ) : null}
        </div>
    )
}
