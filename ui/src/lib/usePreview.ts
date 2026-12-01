import {useEffect, useState} from 'react'
import {keepPreviousData, queryOptions, useQuery} from '@tanstack/react-query'
import type {z} from 'zod'

/** How long a preview that waits for VODLoft, such as for a listing it needs, waits before it asks again. */
const BUSY_POLL_MS = 2000

/** A draft as the server gets it, once it has stopped changing for ``ms``; at once with no delay. */
export function useSettled<T>(value: T, ms: number): T {
    const [settled, setSettled] = useState(value)
    useEffect(() => {
        if (ms <= 0) return
        const timer = window.setTimeout(() => setSettled(value), ms)
        return () => window.clearTimeout(timer)
    }, [value, ms])
    return ms <= 0 ? value : settled
}

/** The message of a preview the server refused: its own words when it gave them, ``fallback`` otherwise. */
export async function previewFailure(response: Response, fallback: string): Promise<Error> {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    return new Error(typeof detail === 'string' ? detail : Array.isArray(detail) && detail[0]?.msg ? String(detail[0].msg) : fallback)
}

export type PreviewQuery<S extends z.ZodType> = {
    /** What is previewed, such as `['collection', slug, 'seasonsReview']`; the draft is added to it. */
    key: readonly unknown[]
    /** The unsaved draft, as the request sends it, or null while there is nothing to preview. */
    draft: string | null
    /** Asks the server about ``draft``. */
    request: (draft: string, signal: AbortSignal) => Promise<Response>
    schema: S
    /** Said when the server refuses without saying why. */
    failure: string
    /** Said when the server cannot be reached; ``failure`` when left out. */
    unreachable?: string
    /** Keep the last preview shown while the next one loads, instead of nothing. */
    keepPrevious?: boolean
    /** Whether the preview waits for VODLoft, such as for work on the collection: it asks again until it does not. */
    busy?: (preview: z.output<S>) => boolean
    enabled?: boolean
    staleTime?: number
}

/** How every preview asks the server what saving a draft would do: keyed by the draft, so a newer draft aborts an
 * older request and its late answer never shows, refused at once with the server's own words, parsed with its schema,
 * and asked again while it waits for VODLoft. For a list of previews, such as one per collection, with useQueries. */
export function previewQuery<S extends z.ZodType>({
    key, draft, request, schema, failure, unreachable = failure, keepPrevious = false, busy, enabled = true, staleTime,
}: PreviewQuery<S>) {
    return queryOptions<z.output<S>, Error>({
        queryKey: [...key, draft],
        enabled: enabled && draft !== null,
        gcTime: 0,
        staleTime,
        // A draft the server refuses is refused again: it shows at once.
        retry: false,
        placeholderData: keepPrevious ? keepPreviousData : undefined,
        queryFn: async ({signal}) => {
            let response: Response
            try {
                response = await request(draft!, signal)
            } catch (caught) {
                if (signal.aborted) throw caught
                throw new Error(unreachable)
            }
            if (!response.ok) throw await previewFailure(response, failure)
            return schema.parse(await response.json())
        },
        refetchInterval: busy ? (found) => found.state.data && busy(found.state.data) ? BUSY_POLL_MS : false : false,
    })
}

/** What saving a form would do, as the server works it out without saving anything (``previewQuery``), asked once the
 * draft stays the same for ``settleMs``. ``current`` says the preview shown is of the draft as it is now. */
export function usePreview<S extends z.ZodType>({settleMs = 300, ...options}: PreviewQuery<S> & {
    /** How long the draft has to stay the same before the server is asked: a draft that is typed into waits. */
    settleMs?: number
}) {
    const asked = useSettled(options.draft, settleMs)
    const query = useQuery(previewQuery({...options, draft: asked}))
    const current = options.draft !== null && asked === options.draft && !query.isPlaceholderData && !query.isFetching
    return {...query, current}
}

/** A POST of the draft as JSON, as most previews take it. */
export function postDraft(url: string) {
    return (draft: string, signal: AbortSignal) => fetch(url, {
        method: 'POST', credentials: 'include', headers: {'Content-Type': 'application/json'}, body: draft, signal,
    })
}

/** Whether a save was refused because what it does changed since the user saw its preview, in a way that matters:
 * the form then shows the preview again, with the server's message, and the user saves once more. */
export function previewChanged(error: unknown): boolean {
    return typeof error === 'object' && error !== null && (error as {status?: unknown}).status === 409
}
