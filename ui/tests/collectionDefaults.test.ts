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

test("a playlist on a Site whose contract gives its lists an order, such as YouTube's, is numbered in that order", () => {
    assert.equal(listedCollectionDefaults(details({kind: 'list', listOrder: 'oldest_first'})).episodeIdentifier, 'numbered')
})

test("a playlist on a Site that tells nothing of its lists, known by the word playlist in its link, is numbered", () => {
    assert.equal(listedCollectionDefaults(details({kind: 'list', playlist: true})).episodeIdentifier, 'numbered')
})

test("a list on a Site whose contract tells no order, such as any site without a contract, is identified by date", () => {
    assert.equal(listedCollectionDefaults(details({kind: 'list'})).episodeIdentifier, 'date_based')
    // A list newest first is a feed, such as a Rumble channel, rather than a playlist.
    assert.equal(listedCollectionDefaults(details({kind: 'list', listOrder: 'newest_first'})).episodeIdentifier, 'date_based')
})
