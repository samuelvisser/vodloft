import {strict as assert} from 'node:assert'
import {test} from 'node:test'

import {siteAllowed, withOtherSites, withSite} from '../src/lib/siteRules'
import {quickSiteRules, quickSiteSettings} from '../src/lib/quickDownloads'

test('a site without a switch of its own follows the other sites', () => {
    const rules = {sites: {youtube: false}, otherSites: true}
    assert.equal(siteAllowed(rules, 'youtube'), false)
    assert.equal(siteAllowed(rules, 'twitch'), true)
})

test('switching the other sites leaves every shown site as it was shown', () => {
    const rules = withOtherSites({sites: {}, otherSites: true}, ['youtube', 'vimeo'], false)
    assert.deepEqual(rules, {sites: {youtube: true, vimeo: true}, otherSites: false})
    assert.equal(siteAllowed(rules, 'twitch'), false)
    assert.deepEqual(withSite(rules, ['youtube', 'vimeo'], 'vimeo', false), {sites: {youtube: true, vimeo: false}, otherSites: false})
})

test('quick download stores its site rules as lists of site keys', () => {
    const settings = {allowedSites: 'youtube, vimeo', blockedSites: 'dailywire', otherSites: true}
    const rules = quickSiteRules(settings)
    assert.deepEqual(rules, {sites: {youtube: true, vimeo: true, dailywire: false}, otherSites: true})
    assert.deepEqual(quickSiteSettings(rules), {allowedSites: 'vimeo,youtube', blockedSites: 'dailywire', otherSites: true})
})
