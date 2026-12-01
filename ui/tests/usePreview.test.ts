import {strict as assert} from 'node:assert'
import {test} from 'node:test'
import {QueryClient, QueryObserver} from '@tanstack/react-query'
import {z} from 'zod'

import {postDraft, previewChanged, previewQuery} from '../src/lib/usePreview'
import {ChangePreviewSchema, effectsEmpty} from '../src/types/schemas/change_preview'

/** Every preview asks the server the same way; these follow one through a real QueryClient, as a dialog's would. */

const Schema = z.object({moves: z.number(), busy: z.string().nullable().default(null)})

type Asked = {draft: string, signal: AbortSignal, answer: (response: Response) => void, fail: (error: Error) => void}

function server() {
    const asked: Asked[] = []
    const request = (draft: string, signal: AbortSignal) => new Promise<Response>((answer, fail) => {
        asked.push({draft, signal, answer, fail})
    })
    return {asked, request}
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {status, headers: {'Content-Type': 'application/json'}})

async function settled(observer: QueryObserver<any, any, any, any, any>, done: (result: any) => boolean) {
    for (let i = 0; i < 50; i++) {
        const result = observer.getCurrentResult()
        if (done(result)) return result
        await new Promise((resolve) => setTimeout(resolve, 0))
    }
    throw new Error('the preview never settled')
}

function preview(request: ReturnType<typeof server>['request'], draft: string | null, extra: object = {}) {
    return previewQuery({key: ['test'], draft, request, schema: Schema, failure: 'Could not look it up.', unreachable: 'Offline.', ...extra})
}

test('a preview asks for its draft, and nothing without one', async () => {
    const client = new QueryClient()
    const {asked, request} = server()
    const observer = new QueryObserver(client, preview(request, null))
    const stop = observer.subscribe(() => {})
    assert.equal(asked.length, 0)
    observer.setOptions(preview(request, '{"a":1}'))
    await settled(observer, () => asked.length === 1)
    assert.equal(asked[0].draft, '{"a":1}')
    asked[0].answer(json({moves: 3}))
    const result = await settled(observer, (found) => found.isSuccess)
    assert.deepEqual(result.data, {moves: 3, busy: null})
    stop()
})

test('a newer draft aborts the older request, and its late answer never shows', async () => {
    const client = new QueryClient()
    const {asked, request} = server()
    const observer = new QueryObserver(client, preview(request, 'A'))
    const stop = observer.subscribe(() => {})
    await settled(observer, () => asked.length === 1)
    observer.setOptions(preview(request, 'B'))
    await settled(observer, () => asked.length === 2)
    assert.equal(asked[0].signal.aborted, true)
    asked[0].answer(json({moves: 99}))
    asked[1].answer(json({moves: 1}))
    const result = await settled(observer, (found) => found.isSuccess)
    assert.equal(result.data.moves, 1)
    stop()
})

test('a refused preview says why at once, in the server\'s words or its own', async () => {
    const client = new QueryClient()
    const {asked, request} = server()
    const observer = new QueryObserver(client, preview(request, 'A'))
    const stop = observer.subscribe(() => {})
    await settled(observer, () => asked.length === 1)
    asked[0].answer(json({detail: [{msg: 'Pick a season'}]}, 422))
    assert.equal((await settled(observer, (found) => found.isError)).error.message, 'Pick a season')

    observer.setOptions(preview(request, 'B'))
    await settled(observer, () => asked.length === 2)
    asked[1].answer(new Response('', {status: 500}))
    assert.equal((await settled(observer, (found) => found.isError)).error.message, 'Could not look it up.')

    observer.setOptions(preview(request, 'C'))
    await settled(observer, () => asked.length === 3)
    asked[2].fail(new TypeError('Failed to fetch'))
    assert.equal((await settled(observer, (found) => found.isError)).error.message, 'Offline.')
    // Refused once is refused again: no retries hold the message back.
    assert.equal(asked.length, 3)
    stop()
})

test('a preview that waits for VODLoft asks again, and stops once it does not', () => {
    const {request} = server()
    const options = preview(request, 'A', {busy: (found: z.output<typeof Schema>) => !!found.busy})
    const interval = options.refetchInterval as (query: {state: {data?: z.output<typeof Schema>}}) => number | false
    assert.equal(interval({state: {data: {moves: 0, busy: 'Listing the playlists'}}}), 2000)
    assert.equal(interval({state: {data: {moves: 2, busy: null}}}), false)
    assert.equal(interval({state: {}}), false)
    assert.equal(preview(request, 'A').refetchInterval, false)
})

test('a draft is posted as JSON with the session', async () => {
    const sent: {url: string, init: RequestInit}[] = []
    const original = globalThis.fetch
    globalThis.fetch = (async (url: string, init: RequestInit) => {
        sent.push({url, init})
        return json({})
    }) as typeof fetch
    try {
        await postDraft('/api/v1/x/preview')('{"a":1}', new AbortController().signal)
    } finally {
        globalThis.fetch = original
    }
    assert.equal(sent[0].url, '/api/v1/x/preview')
    assert.equal(sent[0].init.method, 'POST')
    assert.equal(sent[0].init.body, '{"a":1}')
    assert.equal(sent[0].init.credentials, 'include')
})

test('a save refused because what it does changed is told apart from other refusals', () => {
    assert.equal(previewChanged(new Response('', {status: 409})), true)
    assert.equal(previewChanged(Object.assign(new Error('changed'), {status: 409})), true)
    assert.equal(previewChanged(new Response('', {status: 422})), false)
    assert.equal(previewChanged(new Error('offline')), false)
})

test('every preview reads the same envelope, with each category empty until the change touches it', () => {
    const preview = ChangePreviewSchema.parse({})
    assert.equal(effectsEmpty(preview.effects), true)
    assert.equal(preview.busy, null)
    const moving = ChangePreviewSchema.parse({effects: {renamed: [{collection: 'Show', count: 2}]}, fingerprint: 'abc'})
    assert.equal(effectsEmpty(moving.effects), false)
    assert.deepEqual(moving.effects.renamed[0].files, [])
    assert.equal(moving.fingerprint, 'abc')
})
