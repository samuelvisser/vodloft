import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
import {dirname, resolve} from 'node:path'
import {fileURLToPath} from 'node:url'
import {test} from 'node:test'
import {transformSync} from 'esbuild'

const require = createRequire(import.meta.url)
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')

// Test-only: CommonJS output, so each module runs with the mocked require it is given.
function transpile(source, filename) {
    return transformSync(source, {
        loader: filename.endsWith('.tsx') ? 'tsx' : 'ts',
        format: 'cjs',
        target: 'es2022',
        jsx: 'automatic',
        sourcefile: filename,
    }).code
}

// Mocks are ES modules: their `default` is the default export, as it is in the real module.
// The button that applies a suggestion, not the ones that copy its code.
const isApply = ({type, props}) => type === 'button' && props.className.includes('instructions-action')
const esModule = (exports) => ({__esModule: true, ...exports})


// Test-only loader: exercise the actual TypeScript without requiring a browser
// or adding a second application test framework. TypeScript is a UI devDependency.
function loadTs(relative, mocks = {}) {
    const filename = resolve(root, relative)
    const source = readFileSync(filename, 'utf8')
    const js = transpile(source, filename)
    const module = {exports: {}}
    new Function('require', 'module', 'exports', js)((name) => {
        if (name in mocks) return esModule(mocks[name])
        if (name.startsWith('.')) return loadTs(resolve(dirname(filename), name + '.ts'), mocks)
        return require(name)
    }, module, module.exports)
    return module.exports
}

const {customIndexReferences, customIndexAdvisoryRequest} = loadTs('src/lib/customIndexAdvisory.ts')
const formatting = loadTs('src/components/LocalMediaProfile/outputTemplateFormatting.ts')

for (const template of [
    '{# {{ "extra" | custom_index }} #}/downloads/{{ title }}.ext',
    '{% raw %}{{ "extra" | custom_index }}{% endraw %}',
    '{%- raw -%}{{ "extra" | custom_index }}{%- endraw -%}',
    '{{ "text containing custom_index" }}',
    '{% set text = "\'extra\' | custom_index" %}',
    'custom_index in ordinary text',
]) {
    test('ignore non-code: ' + template, () => {
        assert.deepEqual(customIndexReferences(template), [])
        assert.equal(customIndexAdvisoryRequest(template, [{key: 'extra'}]), null)
    })
}

test('discover distinct literal keys in expressions, assignments and branches', () => {
    const template = '{% set n="extra-one"|custom_index %}{% if flag %}{{("other")|custom_index}}{% endif %}{{ "extra-one"|custom_index }}'
    assert.deepEqual(customIndexReferences(template), ['extra-one', 'other'])
})

test('no request for absent definitions, no references or undefined-only references', () => {
    const source = '{{ "extra" | custom_index }}'
    assert.equal(customIndexAdvisoryRequest(source, []), null)
    assert.equal(customIndexAdvisoryRequest(source, [{key: 'other'}]), null)
    assert.equal(customIndexAdvisoryRequest('{{ title }}', [{key: 'extra'}]), null)
})

test('request reflects unsaved definitions, not example values or profile state', () => {
    const source = '{{ "extra" | custom_index }}'
    assert.deepEqual(JSON.parse(customIndexAdvisoryRequest(source, [{key: 'extra'}])), {
        outputTemplate: source, indexingValueKeys: ['extra'],
    })
    assert.equal(customIndexAdvisoryRequest(source, []), null)
    assert.equal(customIndexAdvisoryRequest(source, [{key: 'extra'}, {key: 'extra'}]),
        customIndexAdvisoryRequest(source, [{key: 'extra'}]))
})

test('set-block suggestion survives editor display/compact round-trip without output whitespace', () => {
    const compact = "{% set plex_ep_id %}{% if is_extra %}other{{ 'extra' | custom_index }}{% else %}S{{ season_num }}E{{ ep_num }}{% endif %}{% endset %}"
    const displayed = formatting.renderEditorOutputTemplate(formatting.parseOutputTemplate(compact)).value
    assert.ok(displayed.includes('\n'))
    assert.equal(formatting.renderCompactOutputTemplate(formatting.parseOutputTemplate(displayed, 'editor')), compact)
})

function componentTree(props, advisoryState = {advisories: [], unavailable: false}) {
    const filename = resolve(root, 'src/components/LocalMediaProfile/CustomIndexAdvisories.tsx')
    const js = transpile(readFileSync(filename, 'utf8'), filename)
    let sentRequest
    // Render the read-only code component too, so assertions see its CodeMirror props.
    const jsx = (type, props, key) => typeof type === 'function' ? type(props) : {type, props, key}
    const dependencies = {
        'react/jsx-runtime': {jsx, jsxs: jsx},
        react: {useMemo: (factory) => factory(), useState: (value) => [value, () => {}], useRef: () => ({current: null})},
        '@fortawesome/react-fontawesome': {FontAwesomeIcon: 'icon'},
        '../../icons/faIcon': {faIcon: () => null},
        './Instructions.css': {},
        '@uiw/react-codemirror': {default: 'static-code'},
        '@codemirror/view': {EditorView: {lineWrapping: 'line-wrapping'}},
        '../../lib/customIndexAdvisory': {customIndexReferences, customIndexAdvisoryRequest},
        '../../lib/useCustomIndexAdvisory': {useCustomIndexAdvisory: (request) => {
            sentRequest = request
            return advisoryState
        }},
        './outputTemplateCodeMirror': {outputTemplateSyntaxExtensions: ['jinja', 'highlighting']},
        './outputTemplateFormatting': formatting,
        './CustomIndexAdvisories.css': {},
        './IndexingValuesEditorButton': {default: 'indexing-values-editor-button'},
        './OutputTemplateEditor.css': {},
        './ReadOnlyOutputTemplateCode.css': {},
    }
    dependencies['./ReadOnlyOutputTemplateCode'] = loadTs(
        'src/components/LocalMediaProfile/ReadOnlyOutputTemplateCode.tsx', dependencies,
    )
    dependencies['../LocalMediaProfile/ReadOnlyOutputTemplateCode'] = dependencies['./ReadOnlyOutputTemplateCode']
    dependencies['../SegmentedOptions/SegmentedOptions'] = loadTs('src/components/SegmentedOptions/SegmentedOptions.tsx', dependencies)
    dependencies['./CodeBox'] = loadTs('src/components/common/CodeBox.tsx', dependencies)
    dependencies['../common/Instructions'] = loadTs('src/components/common/Instructions.tsx', dependencies)
    const module = {exports: {}}
    new Function('require', 'module', 'exports', js)((name) => esModule(dependencies[name]), module, module.exports)
    const tree = module.exports.default(props)
    const elements = []
    function visit(node) {
        if (Array.isArray(node)) {node.forEach(visit); return}
        if (node && typeof node === 'object') {
            elements.push(node)
            visit(node.props?.children)
        }
    }
    visit(tree)
    return {tree, elements, sentRequest}
}

test('component shows one nonblocking missing-definition warning per key without API work', () => {
    const result = componentTree({
        template: '{{"a"|custom_index}}-{{"b"|custom_index}}', indexingValues: [], onApply: assert.fail,
    })
    assert.equal(result.sentRequest, null)
    assert.equal(result.elements.filter((node) => node.props.role === 'status').length, 2)
    assert.equal(result.elements.filter((node) => node.type === 'button').length, 0)
    // Each warning offers to add its key through the Indexing values editor.
    assert.deepEqual(
        result.elements.filter((node) => node.type === 'indexing-values-editor-button').map((node) => node.props.addKey),
        ['a', 'b'],
    )
})

test('suggestions require explicit review/apply; warnings without suggestions remain visible', () => {
    const applied = []
    const result = componentTree({
        template: '{{"a"|custom_index}}-{{"b"|custom_index}}',
        indexingValues: [{key: 'a'}, {key: 'b'}],
        onApply: (value) => applied.push(value),
    }, {advisories: [
        {key: 'a', message: 'Every episode', suggestion: {
            before: '{% set n="a"|custom_index %}', after: '{% set n %}{{"a"|custom_index}}{% endset %}',
            outputTemplate: 'explicitly reviewed replacement',
        }},
        {key: 'b', message: 'Every episode', suggestion: null},
    ], unavailable: false})
    assert.deepEqual(applied, [])
    assert.equal(result.elements.filter((node) => node.props.role === 'status').length, 2)
    assert.equal(result.elements.filter((node) => node.type === 'details').length, 1)
    const examples = result.elements.filter((node) => node.type === 'static-code')
    assert.equal(examples.length, 2)
    assert.ok(examples.every(({props}) => props.editable === false))
    const button = result.elements.find(isApply)
    assert.equal(button.props.type, 'button')
    button.props.onClick()
    assert.deepEqual(applied, ['explicitly reviewed replacement'])
})
