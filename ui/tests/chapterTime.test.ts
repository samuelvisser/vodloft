import {strict as assert} from 'node:assert'
import {test} from 'node:test'

import {formatChapterTime, parseChapterTime} from '../src/lib/chapterTime'
import {chaptersFormSchema} from '../src/types/schemas/episode_chapters'

test('chapter times read as people write them', () => {
    assert.equal(formatChapterTime(0), '0:00')
    assert.equal(formatChapterTime(95), '1:35')
    assert.equal(formatChapterTime(3723.5), '1:02:03.5')
    assert.equal(formatChapterTime(95, {long: true}), '0:01:35')
    assert.equal(parseChapterTime('1:35'), 95)
    assert.equal(parseChapterTime(' 1:02:03 '), 3723)
    assert.equal(parseChapterTime('45'), 45)
    assert.equal(parseChapterTime('0:12,5'), 12.5)
    assert.equal(parseChapterTime('1:75'), null)
    assert.equal(parseChapterTime('abc'), null)
    assert.equal(parseChapterTime(''), null)
    for (const seconds of [0, 59, 61.25, 3599, 3600, 7322.125]) {
        assert.equal(parseChapterTime(formatChapterTime(seconds)), seconds)
    }
})

test('the chapter editor refuses a start after the end and two at the same moment', () => {
    const schema = chaptersFormSchema(600)
    const refused = schema.safeParse({chapters: [
        {title: 'One', start: '0:00'}, {title: 'Two', start: '0'}, {title: 'Late', start: '10:00'}, {title: ' ', start: '1:00'},
    ]})
    assert.equal(refused.success, false)
    const where = refused.error!.issues.map((issue) => issue.path.join('.')).sort()
    assert.deepEqual(where, ['chapters.1.start', 'chapters.2.start', 'chapters.3.title'])
    assert.equal(schema.safeParse({chapters: [{title: 'One', start: '0:00'}, {title: 'Two', start: '5:00'}]}).success, true)
})
