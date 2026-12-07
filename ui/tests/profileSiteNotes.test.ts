import assert from 'node:assert/strict'
import test from 'node:test'

import {appliesToSites, namesProfileSites} from '../src/types/local_media_profile'
import type {LocalMediaProfileSitesRead} from '../src/types/schemas/local_media_profile_base'

const site = (key: string, name: string, profileTypes = ['collection', 'video']) => ({key, name, profileTypes}) as never

const sitesRead = (...sites: never[]) => ({sites, upcomingProfileTypes: ['collection', 'video']}) as unknown as LocalMediaProfileSitesRead

test('the form names Sites only when a profile can be for more than one', () => {
    const one = sitesRead(site('youtube', 'YouTube'))
    assert.equal(namesProfileSites(one, 'collection'), false)
    // Upcoming sites alone don't make the note worth showing.
    assert.equal(appliesToSites(one, 'collection', {sites: [{name: 'YouTube'}], upcoming: true}), '')

    const two = sitesRead(site('youtube', 'YouTube'), site('npo', 'NPO Start'))
    assert.equal(namesProfileSites(two, 'collection'), true)
    assert.equal(appliesToSites(two, 'collection', {sites: [{name: 'YouTube'}], upcoming: true}), 'Applies to YouTube and upcoming sites.')
    assert.equal(appliesToSites(two, 'collection', {sites: [], upcoming: false}), '')
})

test('only the Sites a profile of this type can be for count', () => {
    const sites = sitesRead(site('youtube', 'YouTube'), site('npo', 'NPO Start', ['collection']))
    assert.equal(namesProfileSites(sites, 'video'), false)
    assert.equal(namesProfileSites(sites, 'collection'), true)
    assert.equal(namesProfileSites(undefined, 'collection'), false)
})
