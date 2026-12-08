import {strict as assert} from 'node:assert'
import {test} from 'node:test'

import {describeAccess} from '../src/lib/accessLabels'

const sites = [{key: 'youtube', name: 'YouTube'}, {key: 'vimeo', name: 'Vimeo'}]

test('the summary says what a limited downloader may do', () => {
    const lines = describeAccess({
        templateKey: 'downloader',
        levels: {quick_downloads: 'view'},
        sites: {sites: {youtube: true, vimeo: false}, otherSites: true},
        membersOnly: false,
        deleteFiles: false,
    }, sites, 'tim')
    assert.equal(lines[0], 'tim sees Quick downloads (own).')
    assert.match(lines[1], /only use YouTube and other sites\./)
    assert.match(lines[2], /not members-only/)
})

test('a user with no site at all cannot look up links', () => {
    const lines = describeAccess({
        templateKey: 'downloader', levels: {quick_downloads: 'view'}, sites: {sites: {}, otherSites: false},
        membersOnly: false, deleteFiles: false,
    }, sites, 'tim')
    assert.match(lines[1], /may not use any site/)
})

test('an administrator is summed up in one line', () => {
    const lines = describeAccess({templateKey: null, levels: {users: 'manage'}, sites: null, membersOnly: false, deleteFiles: false}, [], 'sam')
    assert.deepEqual(lines, ['sam is an administrator: everything, including managing users.'])
})
