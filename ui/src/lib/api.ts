/** How the UI reaches the VODLoft backend. */

/** The API version this UI speaks. The UI ships with the backend, so it always speaks the backend's newest. */
export const API_VERSION = 'v1'

/** Where the backend's API is, before any version: ``API_URL`` from the app config, ``/api`` by default. */
function apiRoot(): string {
    return ((globalThis as any).appConfig?.API_URL || '/api').replace(/\/+$/, '')
}

/** The address of ``path`` in the API version this UI speaks, such as ``apiUrl('/videos')``. */
export function apiUrl(path = ''): string {
    return `${apiRoot()}/${API_VERSION}${path}`
}

/** The Site a refusal says to sign in on: a link that Site only shows to someone signed in there. */
export type SignInNeeded = {siteKey: string, siteName: string}

/** A refused request, with the backend's explanation as its message, and the Site to sign in on when that is why. */
export class ApiError extends Error {
    readonly status: number
    readonly signIn: SignInNeeded | null

    constructor(message: string, status: number, signIn: SignInNeeded | null = null) {
        super(message)
        this.name = 'ApiError'
        this.status = status
        this.signIn = signIn
    }
}

/** The Site an answer of the backend says to sign in on, as ``signIn`` beside its explanation, or null. */
export function signInNeeded(body: unknown): SignInNeeded | null {
    const signIn = (body as {signIn?: Partial<SignInNeeded>} | null)?.signIn
    return typeof signIn?.siteKey === 'string' && typeof signIn.siteName === 'string'
        ? {siteKey: signIn.siteKey, siteName: signIn.siteName}
        : null
}

function bodyDetail(body: any, status: number): string {
    if (typeof body?.detail === 'string' && body.detail.trim()) return body.detail
    // A refusal about one field, made for a form, read where no form shows it.
    const messages = Array.isArray(body?.detail)
        ? body.detail.map((item: {msg?: unknown}) => item?.msg).filter((msg: unknown) => typeof msg === 'string' && msg.trim())
        : []
    if (messages.length) return messages.join(' ')
    return `HTTP ${status}`
}

async function responseBody(response: Response): Promise<unknown> {
    try {
        return await response.json()
    } catch {
        // Keep the status text when the body is not JSON.
        return null
    }
}

/** The backend's explanation of a refused request, or its HTTP status when it gave none. */
export async function errorDetail(response: Response): Promise<string> {
    return bodyDetail(await responseBody(response), response.status)
}

export async function responseError(response: Response): Promise<ApiError> {
    const body = await responseBody(response)
    return new ApiError(bodyDetail(body, response.status), response.status, signInNeeded(body))
}

/** A request to the backend with the session cookie, sending ``json`` as the body when given. */
export function apiFetch(path: string, {json, headers, ...init}: RequestInit & {json?: unknown} = {}): Promise<Response> {
    return fetch(apiUrl(path), {
        credentials: 'include',
        ...init,
        headers: json === undefined ? headers : {'Content-Type': 'application/json', ...headers},
        body: json === undefined ? init.body : JSON.stringify(json),
    })
}

/** A request whose answer is read with ``parse``, such as a Zod schema's; a refusal throws an ``ApiError``. */
export async function apiJson<T>(
    path: string, parse: (data: unknown) => T, init?: RequestInit & {json?: unknown},
): Promise<T> {
    const response = await apiFetch(path, init)
    if (!response.ok) throw await responseError(response)
    return parse(await response.json())
}

/** The full address of one of VODLoft's public paths, such as an IPTV playlist, on the address VODLoft is reached on. */
export function publicAddress(path: string): string {
    const base = apiRoot().replace(/\/api$/, '')
    return new URL(`${base}${path}`, window.location.href).href
}
