/**
 * What the extension's popup and background share: the browser's extension API, the address of the user's VODLoft,
 * and telling a VODLoft that is down from one that refused.
 */
import {API_VERSION, ApiError} from '../lib/api'
import type {AuthMe} from '../lib/access'
import type {QuickDownloadSettingsForUser} from '../lib/quickDownloads'

/* eslint-disable @typescript-eslint/no-explicit-any */
/** Firefox's ``browser`` or Chrome's ``chrome``: both take promises in Manifest V3. */
export const ext: any = (globalThis as any).browser ?? (globalThis as any).chrome
/** Firefox alone can tell its own version; Chrome has a ``browser`` namespace too nowadays. */
export const isFirefox = typeof ext?.runtime?.getBrowserInfo === 'function'

const ADDRESS_KEY = 'vodloft'

/** The address VODLoft is reached on, without a trailing slash, or null before the user gave one. */
export async function storedAddress(): Promise<string | null> {
    const {[ADDRESS_KEY]: address} = await ext.storage.local.get(ADDRESS_KEY)
    return typeof address === 'string' && address ? address : null
}

export async function storeAddress(address: string): Promise<void> {
    await ext.storage.local.set({[ADDRESS_KEY]: address})
}

/** The address the user typed, as the origin and path VODLoft is reached on. */
export function normalAddress(typed: string): string {
    let text = typed.trim()
    if (!/^https?:\/\//i.test(text)) text = `https://${text}`
    const url = new URL(text)
    return `${url.origin}${url.pathname.replace(/\/+$/, '')}`
}

/** Access to the VODLoft address: the extension talks to its API from its own pages, which need it. */
export function vodloftOrigins(address: string) {
    return {origins: [`${new URL(address).origin}/*`]}
}

/** Point VODLoft's own API code at the user's VODLoft, as its UI's config does. */
export function connectTo(address: string): void {
    (globalThis as any).appConfig = {API_URL: `${address}/api`}
}

/**
 * Why this extension cannot work with the VODLoft at ``address``, or null when it can: VODLoft lists the API versions
 * it answers at ``/api/versions``, outside every version, so this works before signing in. The extension is updated
 * apart from VODLoft, so either can be the older one. Throws as a request does when VODLoft does not answer.
 */
export async function apiVersionProblem(address: string): Promise<string | null> {
    const response = await fetch(`${address}/api/versions`, {credentials: 'include'})
    if (response.status >= 502 && response.status <= 504) throw new ApiError('VODLoft does not answer.', response.status)
    const listed: unknown = response.ok ? await response.json().catch(() => null) : null
    const versions = (listed as {versions?: unknown} | null)?.versions
    if (!Array.isArray(versions)) {
        return 'This VODLoft is older than the extension. Update VODLoft to use the extension with it.'
    }
    if (versions.includes(API_VERSION)) return null
    return 'This VODLoft is newer than the extension. Download the extension again from VODLoft, on Add media, and load it in place of this one.'
}

/** VODLoft did not answer: it is down, restarting, or the network is. */
export function unreachable(exc: unknown): boolean {
    if (exc instanceof ApiError) return exc.status === 502 || exc.status === 503 || exc.status === 504
    // fetch rejects with a TypeError when nothing answers.
    return exc instanceof TypeError
}

export function signedOut(exc: unknown): boolean {
    return exc instanceof ApiError && exc.status === 401
}

export function messageOf(exc: unknown): string {
    return exc instanceof Error ? exc.message : String(exc)
}

export const isWebPage = (url: unknown): url is string => typeof url === 'string' && /^https?:\/\//i.test(url)

/** What the user's account could do, and its Quick download settings, the last time VODLoft answered: for when it
 *  does not, and for downloads started without the popup. Kept with the address they came from, so another VODLoft
 *  starts without them. */
export const LAST_KNOWN_KEY = 'lastKnown'
export type LastKnown = {address: string; access?: AuthMe; settings?: QuickDownloadSettingsForUser}

export async function lastKnownAt(address: string): Promise<LastKnown | undefined> {
    const {[LAST_KNOWN_KEY]: known} = await ext.storage.local.get(LAST_KNOWN_KEY)
    return known?.address === address ? known as LastKnown : undefined
}
