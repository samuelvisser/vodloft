import {strict as assert} from 'node:assert'
import {test} from 'node:test'

import {listedCollectionDefaults} from '../src/components/AddCollectionPage/collectionDefaults'
import {CollectionDetailsReadSchema, type CollectionDetailsRead} from '../src/types/schemas/source'

function details(fields: Partial<CollectionDetailsRead>): CollectionDetailsRead {
    return CollectionDetailsReadSchema.parse({
        sourceKey: 'ytdlp', slug: 'xqc', title: 'xQc', description: null, thumbnailLandscapePath: null,
        sharingUrl: 'https://kick.com/xqc/videos', authorName: 'xQc', authorSlug: 'xqc', probableCollectionType: 'series',
        seasons: [], kind: 'channel', membershipLevel: 'FREE', ...fields,
    })
}

test("a channel, such as a Kick channel's videos, is identified by date", () => {
    assert.deepEqual(listedCollectionDefaults(details({})), {type: 'series', episodeIdentifier: 'date_based'})
})

test("a playlist is numbered in the playlist's order", () => {
    assert.equal(listedCollectionDefaults(details({kind: 'list'})).episodeIdentifier, 'numbered')
})
