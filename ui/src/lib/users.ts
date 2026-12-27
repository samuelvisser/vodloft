import {useQuery} from '@tanstack/react-query'
import {
    AccessOptionsReadSchema,
    UserAccountsSettingsReadSchema,
    UserReadSchema,
    SingleSignOnSettingsReadSchema,
    type SingleSignOnSettingsRead,
    type AccessOptionsRead,
    type UserAccountsSettingsRead,
    type UserRead,
} from '../types/schemas/user'
import {apiUrl} from './api'

function base(): string {
    return (apiUrl()).replace(/\/+$/, '')
}

async function readJson<T>(path: string, parse: (data: unknown) => T, signal?: AbortSignal): Promise<T> {
    const response = await fetch(`${base()}${path}`, {credentials: 'include', signal})
    if (!response.ok) throw new Error(await errorMessage(response))
    return parse(await response.json())
}

export async function errorMessage(response: Response): Promise<string> {
    try {
        const payload = await response.json()
        if (typeof payload?.detail === 'string') return payload.detail
        if (Array.isArray(payload?.detail) && typeof payload.detail[0]?.msg === 'string') return payload.detail[0].msg
    } catch {
        // No JSON error body.
    }
    return `Something went wrong (HTTP ${response.status})`
}

export const USERS_KEY = ['users'] as const
export const USER_ACCOUNTS_KEY = ['userAccountsSettings'] as const

export function useUsers(enabled = true) {
    return useQuery<UserRead[]>({
        queryKey: USERS_KEY,
        enabled,
        queryFn: ({signal}) => readJson('/users', (data) => UserReadSchema.array().parse(data), signal),
    })
}

export function useUserAccountsSettings() {
    return useQuery<UserAccountsSettingsRead>({
        queryKey: USER_ACCOUNTS_KEY,
        queryFn: ({signal}) => readJson('/users/settings', (data) => UserAccountsSettingsReadSchema.parse(data), signal),
    })
}

export const SINGLE_SIGN_ON_KEY = ['singleSignOnSettings'] as const

export function useSingleSignOnSettings(enabled = true) {
    return useQuery<SingleSignOnSettingsRead>({
        queryKey: SINGLE_SIGN_ON_KEY,
        enabled,
        queryFn: ({signal}) => readJson('/users/single-sign-on', (data) => SingleSignOnSettingsReadSchema.parse(data), signal),
    })
}

/** Where the browser goes to sign in through the provider, or to link the signed-in user to it. */
export function singleSignOnStartUrl(link = false): string {
    const query = new URLSearchParams({returnTo: window.location.origin})
    if (link) query.set('link', 'true')
    return `${base()}/auth/oidc/start?${query}`
}

/** The address the provider sends the browser back to, to enter at the provider. */
export function singleSignOnRedirectUri(): string {
    return new URL(`${base()}/auth/oidc/callback`, window.location.origin).toString()
}

/** What the sign-in page and Your account say when signing in through the provider did not work. */
export const SINGLE_SIGN_ON_ERRORS: Record<string, string> = {
    provider: 'VODLoft could not talk to the sign-in provider. Try again, or ask the person who runs VODLoft to check its settings.',
    cancelled: 'Signing in at the provider was cancelled.',
    expired: 'Signing in took too long. Please try again.',
    token: 'The sign-in provider’s answer could not be trusted, so you were not signed in. The VODLoft log says why.',
    username: 'The sign-in provider did not say what your username is, so VODLoft could not create your account.',
    unknown_user: 'You signed in at the provider, but no VODLoft user is linked to you yet. Ask the person who runs VODLoft to add you.',
    disabled: 'Your VODLoft user is disabled. Ask the person who runs VODLoft.',
    linked_elsewhere: 'That account at the sign-in provider is already linked to another VODLoft user.',
    off: 'Single sign-on is not switched on.',
}

export function singleSignOnError(code: string | null): string | null {
    if (!code) return null
    return SINGLE_SIGN_ON_ERRORS[code] ?? 'Signing in through the provider did not work. Please try again.'
}

export function useAccessOptions() {
    return useQuery<AccessOptionsRead>({
        queryKey: ['accessOptions'],
        staleTime: Infinity,
        queryFn: ({signal}) => readJson('/users/access-options', (data) => AccessOptionsReadSchema.parse(data), signal),
    })
}

/** Send a request to the users API; the caller decides what a failure means. */
export function usersRequest(path: string, method: string, body?: unknown): Promise<Response> {
    return fetch(`${base()}/users${path}`, {
        method,
        credentials: 'include',
        headers: body === undefined ? undefined : {'Content-Type': 'application/json'},
        body: body === undefined ? undefined : JSON.stringify(body),
    })
}
