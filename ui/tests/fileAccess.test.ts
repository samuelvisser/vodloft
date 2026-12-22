import assert from 'node:assert/strict'
import test from 'node:test'
import {accessSteps, deleteSteps} from '../src/lib/fileAccess'

const commands = (access: Parameters<typeof accessSteps>[0]) => accessSteps(access)
    .flatMap(({command, choices}) => [command, ...(choices ?? []).map((choice) => choice.command)]).filter((command) => command !== undefined)

test('giving the files away or running as their owner is a choice, as doing both undoes the first', () => {
    const access = {user: '1000:1000', owner: '1026:100', container: true, deletes: null, bundles: [], paths: ['/downloads/a.mp4']}
    assert.equal(accessSteps(access)[0].choices?.length, 2)
    assert.equal(accessSteps({...access, owner: null})[0].choices, undefined)
})

test('a container gets commands for exactly its files, whatever their names', () => {
    assert.deepEqual(commands({
        user: '1000:1000', owner: '1026:100', container: true, deletes: null, bundles: [], paths: ['/downloads/It\'s $HOME.mp4', '/downloads/-b.mp4'],
    }), [
        `docker exec -u root vodloft chown 1000:1000 -- \\\n  '/downloads/It'\\''s $HOME.mp4' \\\n  '/downloads/-b.mp4'`,
        `printf '\\nPUID=1026\\nPGID=100\\n' >> .env &&\ndocker compose up -d`,
    ])
})

test('without a container, VODLoft can join the group of the files instead of running as their owner', () => {
    const access = {
        user: '998:998', owner: '1026:100', container: false, deletes: null, paths: ['/media', '/media/a.m3u8'], bundles: ['/media/a.hls'],
        group: {name: 'media', user: 'vodloft'},
    }
    assert.equal(
        commands(access)[1],
        `sudo usermod -aG 'media' 'vodloft' &&\nsudo chmod g+rwX -- \\\n  '/media' \\\n  '/media/a.m3u8' &&\nsudo chmod -R g+rwX -- '/media/a.hls' &&\n`
        + 'sudo systemctl restart vodloft',
    )
    assert.ok(accessSteps(access).every(({text}) => !String(text).includes(':ro')))
})

test('without a container, or an owner VODLoft can run as, the files are given to VODLoft', () => {
    assert.deepEqual(commands({user: '998:998', owner: '1026:100', container: false, deletes: null, bundles: [], paths: ['/media/a.mp4']}), [
        `sudo chown 998:998 -- '/media/a.mp4'`,
    ])
    assert.equal(commands({user: '1000:1000', owner: null, container: true, deletes: null, bundles: [], paths: ['/downloads/a.mp4']}).length, 1)
})

test('files the user wanted gone are deleted by the command, without giving VODLoft access first', () => {
    const access = {user: '1000:1000', owner: '1026:100', deletes: [5], bundles: [], paths: ['/downloads/a.mp4', '/downloads/a.nfo']}
    const [first, ...rest] = deleteSteps({...access, container: true})
    assert.equal(first.command, `docker exec -u root vodloft rm -- \\\n  '/downloads/a.mp4' \\\n  '/downloads/a.nfo'`)
    assert.ok(rest.every(({command}) => command === undefined))
    const onDelete = async () => {}
    assert.equal(deleteSteps({...access, container: true}, onDelete).at(-1)?.action?.run, onDelete)
    assert.equal(deleteSteps({...access, container: false})[0].command, `sudo rm -- \\\n  '/downloads/a.mp4' \\\n  '/downloads/a.nfo'`)
})

test('the folder of an HLS bundle is changed or deleted with everything in it, and no other folder is', () => {
    const access = {user: '1000:1000', owner: null, container: false, paths: ['/m', '/m/a.m3u8'], bundles: ['/m/a.hls']}
    assert.deepEqual(commands({...access, deletes: null}), [
        `sudo chown 1000:1000 -- \\\n  '/m' \\\n  '/m/a.m3u8' &&\nsudo chown -R 1000:1000 -- '/m/a.hls'`,
    ])
    assert.equal(deleteSteps({...access, paths: ['/m/a.m3u8'], deletes: [5]})[0].command, `sudo rm -r -- \\\n  '/m/a.m3u8' \\\n  '/m/a.hls'`)
})
