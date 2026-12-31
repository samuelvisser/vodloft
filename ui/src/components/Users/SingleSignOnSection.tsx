import {useMemo, useState} from 'react'
import {Controller, useForm} from 'react-hook-form'
import {z} from 'zod'
import {zodResolver} from '@hookform/resolvers/zod'
import {useQueryClient} from '@tanstack/react-query'
import toast from '../../lib/toast'

import {SettingsSection, SelectField, TextField, ToggleField} from '../Settings/SettingsControls'
import {
    SINGLE_SIGN_ON_KEY,
    USERS_KEY,
    errorMessage,
    singleSignOnRedirectUri,
    usersRequest,
} from '../../lib/users'
import {buildServerAwareSubmit} from '../../utils/buildServerAwareSubmit'
import {createSelectRegistry} from '../../utils/selectRegistry'
import type {AccessOptionsRead, SingleSignOnSettingsRead} from '../../types/schemas/user'

const SingleSignOnSchema = z.object({
    enabled: z.boolean().default(false),
    providerName: z.string().trim().max(64, 'Use at most 64 characters').default(''),
    issuer: z.string().trim().max(512).refine(
        (value) => value === '' || /^https?:\/\/[^\s/?#]+[^\s?#]*$/.test(value),
        'Enter the provider’s issuer address, starting with https://',
    ).default(''),
    clientId: z.string().trim().max(255).default(''),
    clientSecret: z.string().max(1024).default(''),
    scopes: z.string().trim().default('openid profile email').refine(
        (value) => value.split(/\s+/).includes('openid'), 'The scopes need openid',
    ),
    usernameClaim: z.string().trim().regex(/^[A-Za-z0-9_.:/-]{1,64}$/, 'Enter the name of one claim, such as preferred_username').default('preferred_username'),
    matchUsernames: z.boolean().default(false),
    createUsers: z.boolean().default(false),
    newUserTemplate: z.string().default('viewer'),
    passwords: z.boolean().default(true),
})
type SingleSignOnValues = z.input<typeof SingleSignOnSchema>

function valuesOf(settings: SingleSignOnSettingsRead): SingleSignOnValues {
    return SingleSignOnSchema.parse({
        enabled: settings.enabled,
        providerName: settings.providerName ?? '',
        issuer: settings.issuer ?? '',
        clientId: settings.clientId ?? '',
        clientSecret: '',
        scopes: settings.scopes,
        usernameClaim: settings.usernameClaim,
        matchUsernames: settings.matchUsernames,
        createUsers: settings.createUsers,
        newUserTemplate: settings.newUserTemplate,
        passwords: settings.passwords,
    })
}

/** Settings › Users: signing in through an OpenID Connect provider, such as Authentik, Authelia or Keycloak. */
export default function SingleSignOnSection({settings, options}: {settings: SingleSignOnSettingsRead, options: AccessOptionsRead}) {
    const queryClient = useQueryClient()
    const [checking, setChecking] = useState(false)
    const redirectUri = singleSignOnRedirectUri()
    const form = useForm<SingleSignOnValues>({
        resolver: zodResolver(SingleSignOnSchema),
        values: valuesOf(settings),
        resetOptions: {keepDirtyValues: false},
    })
    const templates = useMemo(() => createSelectRegistry(
        'single-sign-on-templates',
        Object.fromEntries(options.templates.filter((template) => template.key !== 'administrator')
            .map((template) => [template.key, {label: template.name}])),
    ), [options.templates])

    const submit = buildServerAwareSubmit<SingleSignOnValues>(
        form,
        async (values) => usersRequest('/single-sign-on', 'PUT', {
            ...values,
            providerName: values.providerName || null,
            issuer: values.issuer || null,
            clientId: values.clientId || null,
            clientSecret: values.clientSecret || null,
        }),
        {
            successStatuses: [200],
            fallbackField: 'issuer',
            rootServerValidationMessage: 'Single sign-on was not saved.',
            onSuccess: async () => {
                await queryClient.invalidateQueries({queryKey: SINGLE_SIGN_ON_KEY})
                await queryClient.invalidateQueries({queryKey: USERS_KEY})
                toast.success('Single sign-on is saved')
            },
        },
    )

    const check = async () => {
        const issuer = form.getValues('issuer')?.trim()
        if (!issuer) {
            form.setError('issuer', {message: 'Enter the provider’s issuer address first'})
            return
        }
        setChecking(true)
        try {
            const response = await usersRequest('/single-sign-on/check', 'POST', {issuer})
            if (!response.ok) throw new Error(await errorMessage(response))
            form.clearErrors('issuer')
            toast.success('VODLoft can reach the provider')
        } catch (error) {
            form.setError('issuer', {message: (error as Error).message})
        } finally {
            setChecking(false)
        }
    }

    const copyRedirect = async () => {
        try {
            await navigator.clipboard.writeText(redirectUri)
            toast.success('Copied the redirect URI')
        } catch {
            toast.error('Copy it from the field instead')
        }
    }

    const {control, watch, formState: {errors, isSubmitting, isDirty}} = form
    const enabled = watch('enabled')
    const createUsers = watch('createUsers')

    return (
        <SettingsSection
            title="Single sign-on"
            description="Let users sign in through your own identity provider with OpenID Connect, such as Authentik, Authelia, Keycloak or Pocket ID."
            defaultOpen={settings.enabled}
        >
            <form className="settings-grid settings-field--wide single-sign-on-form" onSubmit={submit} noValidate>
                {errors.root && <div className="form-error-card settings-field--wide" role="alert">{String(errors.root.message)}</div>}

                <Controller control={control} name="enabled" render={({field}) => (
                    <ToggleField
                        id="sso-enabled"
                        label="Sign in through the provider"
                        checked={Boolean(field.value)}
                        onChange={field.onChange}
                        wide
                        help={settings.linkedUsers
                            ? `${settings.linkedUsers} user${settings.linkedUsers === 1 ? ' is' : 's are'} linked to the provider.`
                            : 'Users who sign in this way still need a VODLoft user: linked by you, by themselves on Your account, or made at their first sign-in.'}
                    />
                )} />

                <div className="settings-field settings-field--wide">
                    <label htmlFor="sso-redirect-uri">Redirect URI</label>
                    <div className="single-sign-on-copy">
                        <input id="sso-redirect-uri" className="input settings-input" readOnly value={redirectUri} onFocus={(event) => event.currentTarget.select()} />
                        <button type="button" className="btn" onClick={() => void copyRedirect()}>Copy</button>
                    </div>
                    <div className="settings-field__help">
                        Create an OpenID Connect application for VODLoft at your provider, as a confidential client, and give it this redirect URI.
                        Open VODLoft at the address its users use when you copy it.
                    </div>
                </div>

                <Controller control={control} name="providerName" render={({field}) => (
                    <TextField id="sso-provider-name" label="Provider name" value={field.value ?? ''} onChange={field.onChange}
                               error={errors.providerName?.message} placeholder="Authentik"
                               help="Shown on the sign-in button: Sign in with …" />
                )} />
                <Controller control={control} name="issuer" render={({field}) => (
                    <div className="settings-field settings-field--wide">
                        <label htmlFor="sso-issuer">Issuer address</label>
                        <div className="single-sign-on-copy">
                            <input id="sso-issuer" className="input settings-input" value={field.value ?? ''}
                                   placeholder="https://auth.example.com/application/o/vodloft/"
                                   aria-invalid={Boolean(errors.issuer)} onChange={field.onChange} onBlur={field.onBlur} />
                            <button type="button" className="btn" disabled={checking} onClick={() => void check()}>
                                {checking ? 'Checking…' : 'Check'}
                            </button>
                        </div>
                        <div className="settings-field__help">The address before /.well-known/openid-configuration.</div>
                        {errors.issuer && <div className="error" role="alert">{String(errors.issuer.message)}</div>}
                    </div>
                )} />
                <Controller control={control} name="clientId" render={({field}) => (
                    <TextField id="sso-client-id" label="Client ID" value={field.value ?? ''} onChange={field.onChange}
                               error={errors.clientId?.message} autoComplete="off" />
                )} />
                <Controller control={control} name="clientSecret" render={({field}) => (
                    <TextField id="sso-client-secret" label="Client secret" value={field.value ?? ''} onChange={field.onChange}
                               error={errors.clientSecret?.message} inputType="password" autoComplete="new-password"
                               placeholder={settings.clientSecretConfigured ? 'Stored — enter a new one to replace it' : ''}
                               help={settings.clientSecretConfigured ? 'VODLoft keeps it encrypted and never shows it again.' : undefined} />
                )} />

                <Controller control={control} name="createUsers" render={({field}) => (
                    <ToggleField
                        id="sso-create-users"
                        label="Create a user at their first sign-in"
                        checked={Boolean(field.value)}
                        onChange={field.onChange}
                        wide
                        help="Anyone your provider lets sign in to this application gets a VODLoft user, without a password of their own. Off: only users you linked may sign in."
                    />
                )} />
                {createUsers && (
                    <Controller control={control} name="newUserTemplate" render={({field}) => (
                        <SelectField id="sso-new-user-template" label="New users may" value={field.value ?? 'viewer'}
                                     registry={templates} onChange={field.onChange} error={errors.newUserTemplate?.message}
                                     help="You can change each user’s access afterwards. Make administrators yourself." />
                    )} />
                )}
                <Controller control={control} name="matchUsernames" render={({field}) => (
                    <ToggleField
                        id="sso-match-usernames"
                        label="Link existing users by username"
                        checked={Boolean(field.value)}
                        onChange={field.onChange}
                        wide
                        help="A first sign-in links the VODLoft user with the same username. Only turn this on when people cannot choose their own username at the provider."
                    />
                )} />
                <Controller control={control} name="passwords" render={({field}) => (
                    <ToggleField
                        id="sso-passwords"
                        label="Users may also sign in with a password"
                        checked={Boolean(field.value)}
                        onChange={field.onChange}
                        wide
                        help="Off: only administrators can still use their password, so a provider that is down never locks you out."
                    />
                )} />

                <details className="single-sign-on-advanced settings-field--wide">
                    <summary>Advanced</summary>
                    <div className="settings-grid">
                        <Controller control={control} name="scopes" render={({field}) => (
                            <TextField id="sso-scopes" label="Scopes" value={field.value ?? ''} onChange={field.onChange}
                                       error={errors.scopes?.message} />
                        )} />
                        <Controller control={control} name="usernameClaim" render={({field}) => (
                            <TextField id="sso-username-claim" label="Username claim" value={field.value ?? ''} onChange={field.onChange}
                                       error={errors.usernameClaim?.message}
                                       help="The claim with the username for new and matched users. An email address gives the part before the @." />
                        )} />
                    </div>
                </details>

                <div className="actions settings-field--wide">
                    <button type="button" className="btn" disabled={!isDirty || isSubmitting} onClick={() => form.reset(valuesOf(settings))}>Undo changes</button>
                    <button type="submit" className="btn btn-primary" disabled={!isDirty || isSubmitting}>
                        {isSubmitting ? 'Saving…' : enabled && !settings.enabled ? 'Check and switch on' : 'Save'}
                    </button>
                </div>
            </form>
        </SettingsSection>
    )
}
