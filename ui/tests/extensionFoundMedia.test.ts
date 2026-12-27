import assert from 'node:assert/strict'
import test from 'node:test'

import {sameMedia, streamOf} from '../src/extension/found'

const MB = 1024 * 1024

test('HLS and DASH playlists are streams, by type or by name', () => {
    assert.equal(streamOf('https://cdn.example.com/a/master.m3u8?token=1', undefined, undefined)?.label, 'HLS stream')
    assert.equal(streamOf('https://cdn.example.com/play', 'application/vnd.apple.mpegurl', 900)?.label, 'HLS stream')
    assert.equal(streamOf('https://cdn.example.com/manifest', 'application/dash+xml', undefined)?.label, 'DASH stream')
})

test('a whole video or audio file is found, a small one is not', () => {
    assert.deepEqual(streamOf('https://cdn.example.com/movie.mp4', 'video/mp4', 80 * MB), {url: 'https://cdn.example.com/movie.mp4', label: 'MP4 file', sizeBytes: 80 * MB})
    assert.equal(streamOf('https://cdn.example.com/song', 'audio/mpeg', 5 * MB)?.label, 'MPEG audio')
    assert.equal(streamOf('https://cdn.example.com/click.mp4', 'video/mp4', 20_000), null)
    // Without a size or a file name, a video type alone may be a preview.
    assert.equal(streamOf('https://cdn.example.com/x', 'video/mp4', undefined), null)
})

test('the pieces a player fetches are no media of their own', () => {
    assert.equal(streamOf('https://cdn.example.com/seg-12.ts', 'video/mp2t', 2 * MB), null)
    assert.equal(streamOf('https://rr1.example.com/videoplayback?itag=22&range=0-1000', 'video/mp4', 50 * MB), null)
    assert.equal(streamOf('https://cdn.example.com/chunk.m4s', 'video/iso.segment', 2 * MB), null)
    assert.equal(streamOf('https://cdn.example.com/page.html', 'text/html', 2 * MB), null)
    assert.equal(streamOf('blob:https://example.com/abc', 'video/mp4', 2 * MB), null)
})

test('a stream asked for again with a fresh token is the same stream', () => {
    assert.equal(sameMedia('https://cdn.example.com/a.m3u8?t=1', 'https://cdn.example.com/a.m3u8?t=2'), true)
    assert.equal(sameMedia('https://cdn.example.com/a.m3u8', 'https://cdn.example.com/b.m3u8'), false)
})
