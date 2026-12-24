import {useCallback, useEffect, useMemo, useRef, useState, type ComponentProps, type CSSProperties} from 'react'
import Locked from '../common/Locked'
import {demoLock} from '../../lib/publicConfig'
import CodeMirror from '@uiw/react-codemirror'
import {
    autocompletion,
    pickedCompletion,
    startCompletion,
    type Completion,
    type CompletionContext,
} from '@codemirror/autocomplete'
import {indentUnit} from '@codemirror/language'
import type {Extension} from '@codemirror/state'
import {EditorView, type ViewUpdate} from '@codemirror/view'
import {Controller, type UseFormReturn, useWatch} from 'react-hook-form'

import {useLocalMediaProfilePreview} from '../../lib/localMediaProfilePreview'
import {
    type LocalMediaProfileTemplateSource,
    useLocalMediaProfileTemplateSources,
    useLocalMediaProfileTemplateVariables,
    useRandomCollectionTemplateSource,
} from '../../lib/localMediaProfileTemplateSources'
import type {LocalMediaProfileMode} from './LocalMediaProfileForm'
import TemplateSourceSelect from './TemplateSourceSelect'
import CustomIndexAdvisories from './CustomIndexAdvisories'
import OpaqueOutputTemplateCode from './OpaqueOutputTemplateCode'
import OutputTemplateStartFields, {FilenameModeField} from './OutputTemplateStartFields'
import CollectionRootNote from './CollectionRootNote'
import {JINJA_FILTERS, TEMPLATE_FUNCTIONS} from './outputTemplateFunctions'
import IndexingValuesEditorButton, {IndexingValuesError} from './IndexingValuesEditorButton'
import MetadataValuesEditorButton from './MetadataValuesEditorButton'
import TemplateReference, {SHEET_QUERY, type ReferenceEntry} from './TemplateReference'
import {useSetExampleEpisode} from './ExampleEpisodeContext'
import {useProfileFit} from './ProfileFit'
import {outputTemplateSyntaxExtensions} from './outputTemplateCodeMirror'
import {
    analyzeJinjaStatement,
    editorPositionForCompactOffset,
    getOpenJinjaBlocks,
    hasLeadingPathPartSpace,
    parseOutputTemplate,
    renderCompactOutputTemplate,
    renderEditorOutputTemplate,
    type JinjaBlockNode,
} from './outputTemplateFormatting'
import {
    BUILT_IN_INDEXING_VALUES,
    getOutputTemplateVariables,
    type OutputTemplateVariable,
} from './outputTemplateVariables'
import type {IndexingValueEntry} from '../../types/schemas/custom_metadata'
import {musicKind} from '../../types/local_media_profile'
import {isExampleSource, useCollectionExamples} from '../../lib/collectionExamples'
import './OutputTemplateEditor.css'
import './OutputTemplateEditorIde.css'

type Props = {
    form: UseFormReturn<any>
    mode: LocalMediaProfileMode
    placeholder: string
    /** Shows a saved profile's template and its examples without letting it be changed here. */
    readOnly?: boolean
    /** A new profile, which starts with the presets open. */
    isCreating?: boolean
    /** Hears the collection root once an example of the collection being added has shown it. */
    onCollectionRoot?: (path: string) => void
}

type TemplateCodeEditorProps = {
    value: string
    placeholder: string
    extensions: ComponentProps<typeof CodeMirror>['extensions']
    invalid: boolean
    onChange: (value: string) => void
    onBlur: () => void
    id?: string
    ariaLabel?: string
    /** The help and error text, when they are not the profile form's own. */
    describedBy?: string
    /** Hears the editor once it exists, so text can be inserted at its cursor. */
    onCreateEditor?: (view: EditorView) => void
}

type JinjaStatement = {
    label: string
    detail: string
    acceptsExpression?: boolean
}

const jinjaStatements: JinjaStatement[] = [
    {label: 'if', detail: 'Start a conditional block', acceptsExpression: true},
    {label: 'elif', detail: 'Add another conditional branch', acceptsExpression: true},
    {label: 'else', detail: 'Add a fallback branch'},
    {label: 'endif', detail: 'End a conditional block'},
    {label: 'for', detail: 'Start a loop', acceptsExpression: true},
    {label: 'endfor', detail: 'End a loop'},
    {label: 'set', detail: 'Assign a value', acceptsExpression: true},
    {label: 'endset', detail: 'End a block assignment'},
    {label: 'block', detail: 'Start a named block', acceptsExpression: true},
    {label: 'endblock', detail: 'End a named block'},
    {label: 'macro', detail: 'Define a macro', acceptsExpression: true},
    {label: 'endmacro', detail: 'End a macro'},
    {label: 'call', detail: 'Call a macro with a body', acceptsExpression: true},
    {label: 'endcall', detail: 'End a call block'},
    {label: 'filter', detail: 'Apply a filter to a block', acceptsExpression: true},
    {label: 'endfilter', detail: 'End a filter block'},
    {label: 'with', detail: 'Start a scoped block', acceptsExpression: true},
    {label: 'endwith', detail: 'End a scoped block'},
    {label: 'raw', detail: 'Start a raw Jinja block'},
    {label: 'endraw', detail: 'End a raw Jinja block'},
    {label: 'autoescape', detail: 'Start an autoescape block', acceptsExpression: true},
    {label: 'endautoescape', detail: 'End an autoescape block'},
]

function filterCompletion(label: string, detail: string, info: string): Completion {
    return {label, type: 'function', detail, info}
}

const vodloftFilterCompletionOptions: Completion[] = TEMPLATE_FUNCTIONS.map(
    ({name, usage, description}) => filterCompletion(name, usage, description),
)

const jinjaNativeFilterCompletionOptions: Completion[] = JINJA_FILTERS.map(
    ({name, usage, description}) => filterCompletion(name, usage, description),
)

type CompletionInfoRect = {
    top: number
    right: number
    bottom: number
    left: number
}

function positionCompletionInfo(list: CompletionInfoRect, info: CompletionInfoRect, space: CompletionInfoRect) {
    const gap = 4
    const infoWidth = info.right - info.left
    const infoHeight = info.bottom - info.top
    const rightSpace = space.right - list.right
    const leftSpace = list.left - space.left
    const canPlaceRight = rightSpace >= infoWidth + gap
    const canPlaceLeft = leftSpace >= infoWidth + gap

    if (canPlaceRight || canPlaceLeft) {
        const placeRight = canPlaceRight && (!canPlaceLeft || rightSpace >= leftSpace)
        return {
            style: `${placeRight ? 'left' : 'right'}: calc(100% + ${gap}px); top: 0`,
        }
    }

    const belowSpace = space.bottom - list.bottom
    const aboveSpace = list.top - space.top
    const placeBelow = belowSpace >= infoHeight + gap || belowSpace >= aboveSpace
    const maxWidth = Math.max(0, space.right - list.left)

    return {
        style: `${placeBelow ? 'top' : 'bottom'}: calc(100% + ${gap}px); left: 0; max-width: ${maxWidth}px`,
    }
}

function statementVariableExpression(statement: string): string | null {
    const keywordMatch = /^\s*([A-Za-z_][A-Za-z0-9_]*)\b/.exec(statement)
    if (!keywordMatch) return null

    const keyword = keywordMatch[1]
    const tail = statement.slice(keywordMatch[0].length)
    if (keyword === 'set') {
        const assignment = tail.indexOf('=')
        return assignment >= 0 ? tail.slice(assignment + 1) : null
    }
    if (keyword === 'for') {
        const iterable = /\bin\b/.exec(tail)
        return iterable ? tail.slice(iterable.index + iterable[0].length) : null
    }
    if (keyword === 'if' || keyword === 'elif' || keyword === 'call' || keyword === 'autoescape') {
        return tail
    }
    return null
}

function activeJinjaExpression(beforeCursor: string): string | null {
    const variableStart = beforeCursor.lastIndexOf('{{')
    const variableEnd = beforeCursor.lastIndexOf('}}')
    const statementStart = beforeCursor.lastIndexOf('{%')
    const statementEnd = beforeCursor.lastIndexOf('%}')

    if (variableStart > variableEnd && variableStart > statementStart) {
        return beforeCursor.slice(variableStart + 2)
    }
    if (statementStart <= statementEnd) return null
    return statementVariableExpression(beforeCursor.slice(statementStart + 2))
}

function isInsideQuotedString(source: string): boolean {
    let quote: "'" | '"' | null = null
    let escaped = false
    for (const character of source) {
        if (escaped) {
            escaped = false
            continue
        }
        if (character === '\\' && quote) {
            escaped = true
            continue
        }
        if (character === "'" || character === '"') {
            quote = quote === character ? null : (quote ?? character)
        }
    }
    return quote !== null
}

function replaceJinjaStatementCompletion(
    view: EditorView,
    completion: Completion,
    from: number,
    to: number,
    insert: string,
    anchorOffset = insert.length,
) {
    const statementStart = view.state.sliceDoc(0, from).lastIndexOf('{%')
    const replaceFrom = statementStart >= 0 ? statementStart + 2 : from
    const closingTag = /^\s*%}/.exec(view.state.sliceDoc(to))
    const replaceTo = closingTag ? to + closingTag[0].length : to
    view.dispatch({
        changes: {from: replaceFrom, to: replaceTo, insert},
        selection: {anchor: replaceFrom + anchorOffset},
        annotations: pickedCompletion.of(completion),
    })
}

function closingBlockCompletion(openBlocks: JinjaBlockNode[], count: number): Completion {
    const blocks = openBlocks.slice(openBlocks.length - count).reverse()
    const closers = blocks.map(({expectedCloser}) => expectedCloser)
    const label = closers.join(', ')
    const insert = closers
        .map((closer, index) => index === 0 ? ` ${closer} %}` : `{% ${closer} %}`)
        .join('')
    const blockLabels = blocks.map(({keyword}) => keyword).join(', ')

    return {
        label,
        type: 'keyword',
        detail: count === 1 ? `Close the ${blockLabels} block` : `Close ${blockLabels} blocks in order`,
        boost: 200 - count,
        apply: (view, completion, from, to) => {
            replaceJinjaStatementCompletion(view, completion, from, to, insert)
        },
    }
}

function structuralEdit(update: ViewUpdate): boolean {
    let structural = false
    update.changes.iterChanges((fromA, toA, _fromB, _toB, inserted) => {
        const added = inserted.toString()
        const removed = update.startState.doc.sliceString(fromA, toA)
        if (added.includes('\n') || added.includes('\r')) return
        if (
            added.includes('/')
            || added.includes('%}')
            || added.includes('}}')
            || added.includes('#}')
            || removed.includes('/')
            || removed.includes('%}')
            || removed.includes('}}')
            || removed.includes('#}')
        ) {
            structural = true
        }
    })
    return structural
}

function formatEditorAfterStructuralEdit(update: ViewUpdate) {
    if (!update.docChanged || !update.state.selection.main.empty || !structuralEdit(update)) return

    const original = update.state.doc.toString()
    const rendered = renderEditorOutputTemplate(parseOutputTemplate(original, 'editor'))
    if (rendered.value === original) return

    const cursor = update.state.selection.main.head
    const compactOffset = renderCompactOutputTemplate(
        parseOutputTemplate(original.slice(0, cursor), 'editor'),
    ).length
    queueMicrotask(() => {
        const view = update.view
        if (view.state.doc.toString() !== original) return
        const anchor = editorPositionForCompactOffset(rendered, compactOffset)
        view.dispatch({
            changes: {from: 0, to: view.state.doc.length, insert: rendered.value},
            selection: {anchor},
        })
    })
}

function indentAfterNewline(update: ViewUpdate) {
    if (!update.docChanged || !update.state.selection.main.empty) return

    let insertedNewline = false
    update.changes.iterChanges((_fromA, _toA, _fromB, _toB, inserted) => {
        if (inserted.toString().includes('\n')) insertedNewline = true
    })
    if (!insertedNewline) return

    const documentAfterEnter = update.state.doc.toString()
    queueMicrotask(() => {
        const view = update.view
        if (view.state.doc.toString() !== documentAfterEnter || !view.state.selection.main.empty) return

        const cursor = view.state.selection.main.head
        const line = view.state.doc.lineAt(cursor)
        if (line.number <= 1) return

        const previousLine = view.state.doc.line(line.number - 1)
        const previousIndent = previousLine.text.match(/^\t*/)?.[0] ?? ''
        const previousContent = previousLine.text.slice(previousIndent.length).trimEnd()
        const statement = previousContent.match(/{%\s*([A-Za-z_][A-Za-z0-9_]*)\b[^%]*(?:%})?\s*$/)
        const info = statement ? analyzeJinjaStatement(statement[0]) : undefined
        const definition = info ? jinjaStatements.find(({label}) => label === info.keyword) : undefined
        const incompleteKeywordNeedsSpace = !!info
            && !previousContent.includes('%}')
            && !!definition?.acceptsExpression
            && previousContent.trimEnd().endsWith(info.keyword)

        const desiredIndent = `${previousIndent}${info?.opensBlock || info?.isBranch ? '\t' : ''}${incompleteKeywordNeedsSpace ? ' ' : ''}`
        const currentIndent = line.text.match(/^[\t ]*/)?.[0] ?? ''
        if (cursor > line.from + currentIndent.length || currentIndent === desiredIndent) return

        view.dispatch({
            changes: {from: line.from, to: line.from + currentIndent.length, insert: desiredIndent},
            selection: {anchor: line.from + desiredIndent.length},
        })
    })
}

/** The template editor's colours, layout and formatting, without the profile form's completions. */
export const templateEditorExtensions = [
    ...outputTemplateSyntaxExtensions,
    indentUnit.of('\t'),
    EditorView.lineWrapping,
    EditorView.updateListener.of(indentAfterNewline),
    EditorView.updateListener.of(formatEditorAfterStructuralEdit),
    EditorView.theme({
        '&': {fontSize: '16px'},
        '.cm-content': {fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace'},
    }),
]

export function TemplateCodeEditor({
                                value,
                                placeholder,
                                extensions,
                                invalid,
                                onChange,
                                onBlur,
                                id = 'mp-path',
                                ariaLabel = 'Output path template',
                                describedBy,
                                onCreateEditor,
                            }: TemplateCodeEditorProps) {
    const canonicalValue = value ?? ''
    const [editorValue, setEditorValue] = useState(() => (
        renderEditorOutputTemplate(parseOutputTemplate(canonicalValue, 'compact')).value
    ))
    const lastCanonicalValue = useRef(canonicalValue)

    useEffect(() => {
        if (canonicalValue === lastCanonicalValue.current) return
        lastCanonicalValue.current = canonicalValue
        setEditorValue(renderEditorOutputTemplate(parseOutputTemplate(canonicalValue, 'compact')).value)
    }, [canonicalValue])

    return (
        <CodeMirror
            id={id}
            className="output-template-code-editor"
            value={editorValue}
            minHeight="96px"
            placeholder={placeholder}
            extensions={extensions}
            basicSetup={{
                lineNumbers: false,
                foldGutter: false,
                highlightActiveLine: false,
                highlightActiveLineGutter: false,
                autocompletion: false,
            }}
            onChange={(nextValue) => {
                setEditorValue(nextValue)
                const compactValue = renderCompactOutputTemplate(parseOutputTemplate(nextValue, 'editor'))
                lastCanonicalValue.current = compactValue
                onChange(compactValue)
            }}
            onBlur={() => {
                setEditorValue((current) => (
                    renderEditorOutputTemplate(parseOutputTemplate(current, 'editor')).value
                ))
                onBlur()
            }}
            aria-label={ariaLabel}
            aria-invalid={invalid}
            aria-describedby={describedBy ?? (invalid ? 'mp-path-error' : 'mp-path-help')}
            onCreateEditor={onCreateEditor}
        />
    )
}

/**
 * Completes variables, filters and Jinja statements as a template is typed: the menu opens after `{{`, `{%` and `|`.
 * Only Collection output templates offer custom_index.
 */
export function useJinjaCompletions(variables: readonly OutputTemplateVariable[], offersCustomIndex: boolean): Extension[] {
    const variableCompletionOptions = useMemo<Completion[]>(
        () => variables.map((variable) => ({
            label: variable.name,
            type: 'variable',
            detail: variable.description,
        })),
        [variables],
    )
    const printVariableCompletionOptions = useMemo<Completion[]>(
        () => variableCompletionOptions.map((option) => ({
            ...option,
            apply: (view, completion, from, to) => {
                const variableStart = view.state.sliceDoc(0, from).lastIndexOf('{{')
                const replaceFrom = variableStart >= 0 ? variableStart + 2 : from
                const closingBraces = /^\s*}}/.exec(view.state.sliceDoc(to))
                const replaceTo = closingBraces ? to + closingBraces[0].length : to
                const insert = ` ${completion.label} }}`
                view.dispatch({
                    changes: {from: replaceFrom, to: replaceTo, insert},
                    selection: {anchor: replaceFrom + insert.length},
                    annotations: pickedCompletion.of(completion),
                })
            },
        })),
        [variableCompletionOptions],
    )
    const statementCompletionOptions = useMemo<Completion[]>(
        () => jinjaStatements
            .filter(({label}) => !label.startsWith('end'))
            .map((statement) => ({
                label: statement.label,
                type: 'keyword',
                detail: statement.detail,
                apply: (view, completion, from, to) => {
                    const insert = ` ${statement.label}${statement.acceptsExpression ? '  ' : ' '}%}`
                    const anchorOffset = statement.acceptsExpression
                        ? ` ${statement.label} `.length
                        : insert.length
                    replaceJinjaStatementCompletion(view, completion, from, to, insert, anchorOffset)
                },
            })),
        [],
    )
    return useMemo(() => {
        const filterCompletionSource = (context: CompletionContext) => {
            const beforeCursor = context.state.sliceDoc(0, context.pos)
            const expression = activeJinjaExpression(beforeCursor)
            if (expression === null) return null

            const filterMatch = /\|\s*([A-Za-z_][A-Za-z0-9_]*)?$/.exec(expression)
            if (!filterMatch) return null
            if (isInsideQuotedString(expression.slice(0, filterMatch.index))) return null

            const currentWord = filterMatch[1] ?? ''
            return {
                from: context.pos - currentWord.length,
                options: [
                    ...vodloftFilterCompletionOptions
                        .filter((option) => offersCustomIndex || option.label !== 'custom_index')
                        .map((option) => currentWord ? option : {...option, boost: 99}),
                    ...jinjaNativeFilterCompletionOptions,
                ],
                validFor: /^(?:[A-Za-z_][A-Za-z0-9_]*)?$/,
            }
        }
        const variableCompletionSource = (context: CompletionContext) => {
            const beforeCursor = context.state.sliceDoc(0, context.pos)
            const variableStart = beforeCursor.lastIndexOf('{{')
            const variableEnd = beforeCursor.lastIndexOf('}}')
            const statementStart = beforeCursor.lastIndexOf('{%')
            const statementEnd = beforeCursor.lastIndexOf('%}')

            if (variableStart > variableEnd && variableStart > statementStart) {
                const expression = beforeCursor.slice(variableStart + 2)
                if (!/^\s*[A-Za-z_][A-Za-z0-9_]*$/.test(expression) && !/^\s*$/.test(expression)) return null
                const currentWord = expression.match(/[A-Za-z_][A-Za-z0-9_]*$/)?.[0] ?? ''

                return {
                    from: context.pos - currentWord.length,
                    options: printVariableCompletionOptions,
                    validFor: /^(?:[A-Za-z_][A-Za-z0-9_]*)?$/,
                }
            }

            if (statementStart <= statementEnd) return null
            const statement = beforeCursor.slice(statementStart + 2)
            const expression = statementVariableExpression(statement)
            if (expression === null) return null

            const currentWord = expression.match(/[A-Za-z_][A-Za-z0-9_]*$/)?.[0] ?? ''
            if (!currentWord && !context.explicit) return null
            const expressionBeforeWord = expression.slice(0, expression.length - currentWord.length)
            if (isInsideQuotedString(expressionBeforeWord)) return null

            const previousSignificantCharacter = expressionBeforeWord.trimEnd().slice(-1)
            if (previousSignificantCharacter === '.' || previousSignificantCharacter === '|') return null

            return {
                from: context.pos - currentWord.length,
                options: variableCompletionOptions,
                validFor: /^(?:[A-Za-z_][A-Za-z0-9_]*)?$/,
            }
        }
        const statementCompletionSource = (context: CompletionContext) => {
            const beforeCursor = context.state.sliceDoc(0, context.pos)
            const statementStart = beforeCursor.lastIndexOf('{%')
            const statementEnd = beforeCursor.lastIndexOf('%}')
            if (statementStart <= statementEnd) return null

            const statement = beforeCursor.slice(statementStart + 2)
            if (!/^\s*[A-Za-z_]*$/.test(statement)) return null
            const currentWord = statement.match(/[A-Za-z_]*$/)?.[0] ?? ''
            const openBlocks = getOpenJinjaBlocks(beforeCursor.slice(0, statementStart))
            const currentBlock = openBlocks[openBlocks.length - 1]
            const hasElse = currentBlock?.branches.some(({statement: branch}) => branch.keyword === 'else') ?? false
            const contextualOptions = openBlocks
                .map((_block, index) => closingBlockCompletion(openBlocks, index + 1))
            const generalOptions = statementCompletionOptions.filter(({label}) => {
                if (label === 'elif') return currentBlock?.keyword === 'if' && !hasElse
                if (label === 'else') {
                    return (currentBlock?.keyword === 'if' || currentBlock?.keyword === 'for') && !hasElse
                }
                return true
            })

            return {
                from: context.pos - currentWord.length,
                options: [...contextualOptions, ...generalOptions],
                validFor: /^[A-Za-z_]*$/,
            }
        }
        const openCompletionsAfterJinjaDelimiter = EditorView.updateListener.of((update) => {
            if (!update.docChanged || !update.state.selection.main.empty) return
            const cursor = update.state.selection.main.head
            if (cursor < 1) return

            const beforeCursor = update.state.doc.sliceString(0, cursor)
            const delimiter = cursor >= 2 ? beforeCursor.slice(-2) : ''
            const justTypedFilter = beforeCursor.endsWith('|') && activeJinjaExpression(beforeCursor) !== null
            if (delimiter === '{{' || delimiter === '{%' || justTypedFilter) {
                queueMicrotask(() => startCompletion(update.view))
            }
        })
        return [
            autocompletion({
                override: [filterCompletionSource, variableCompletionSource, statementCompletionSource],
                positionInfo: (_view, list, _option, info, space) => positionCompletionInfo(list, info, space),
            }),
            openCompletionsAfterJinjaDelimiter,
        ]
    }, [offersCustomIndex, printVariableCompletionOptions, statementCompletionOptions, variableCompletionOptions])
}

function PreviewPathPart({part}: { part: string }) {
    const leadingSpaceCount = part.match(/^ +/)?.[0].length ?? 0
    return (
        <>
            {leadingSpaceCount > 0 && (
                <span
                    title={leadingSpaceCount === 1 ? 'Leading space' : `${leadingSpaceCount} leading spaces`}
                    aria-label={leadingSpaceCount === 1 ? 'leading space' : `${leadingSpaceCount} leading spaces`}
                >
                    {'␣'.repeat(leadingSpaceCount)}
                </span>
            )}
            {part.slice(leadingSpaceCount)}
        </>
    )
}

function PreviewLoadingIndicator() {
    return (
        <span
            className="template-preview-loading-indicator"
            role="status"
            aria-label="Loading example"
        >
            <span/>
            <span/>
            <span/>
        </span>
    )
}

function PreviewPath({path}: { path: string }) {
    const absolute = path.startsWith('/')
    const parts = path.split('/').filter(Boolean)
    if (!absolute || parts.length < 2) return <code>{path}</code>

    return (
        <code className="template-preview-path-tree" title={path}>
            {parts.map((part, index) => (
                <span
                    key={`${part}-${index}`}
                    className="template-preview-path-segment"
                    style={{'--template-path-depth': index} as CSSProperties}
                >
                    <span className="template-preview-path-branch" aria-hidden="true">{index === 0 ? '' : '└─ '}</span>
                    {index === 0 ? '/' : ''}<PreviewPathPart part={part}/>{index < parts.length - 1 ? '/' : ''}
                </span>
            ))}
        </code>
    )
}

const FILENAME_MODE_NAMES: Record<string, string> = {
    unrestricted: 'Unrestricted',
    windows: 'Windows',
    restricted: 'Restricted',
}

const NO_SOURCES: LocalMediaProfileTemplateSource[] = []

function describeTypedCharacter(char: string): string {
    if (char === ' ') return 'space'
    if (char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127) return 'control character'
    return char
}

function referenceEntry(variable: OutputTemplateVariable): ReferenceEntry {
    return {
        code: variable.name, insert: `{{ ${variable.name} }}`,
        description: variable.description, short: variable.short, readMore: variable.readMore,
    }
}

export default function OutputTemplateEditor({form, mode, placeholder, readOnly = false, isCreating = false, onCollectionRoot}: Props) {
    const {control, formState: {errors}} = form
    const template = useWatch({control, name: 'outputTemplate'}) ?? ''
    const preferredFormat = useWatch({control, name: 'preferredFormat'}) ?? ''
    const filenameRestrictionMode = useWatch({control, name: 'filenameRestrictionMode'})
    const collectionScope = useWatch({control, name: 'collectionScope'}) ?? 'podcast-and-series'
    const videoScope = useWatch({control, name: 'videoScope' as any}) ?? 'both'
    const sourceLabel = mode !== 'collection'
        ? ({videos: 'Example video', movies: 'Example movie'} as Record<string, string>)[videoScope] ?? 'Example video or movie'
        : ({tracks: 'Example track', music_videos: 'Example music video'} as Record<string, string>)[musicKind(collectionScope, preferredFormat) ?? ''] ?? 'Example episode'
    const indexingValues = useWatch({control, name: 'indexingValues'}) ?? []
    const watchedSiteKeys = useWatch({control, name: 'siteKeys'}) as string[] | null | undefined
    const siteKeys = Array.isArray(watchedSiteKeys) ? watchedSiteKeys : undefined
    const siteKeysKey = siteKeys ? [...siteKeys].sort().join(',') : null
    // A Collection profile's own episode title and description render for the same example as the path.
    const [episodeTitleTemplate, episodeDescriptionTemplate] = useWatch({
        control, name: ['episodeTitleTemplate', 'episodeDescriptionTemplate'],
    }) as [string | null | undefined, string | null | undefined]
    const setExampleEpisode = useSetExampleEpisode()
    const rawLocalMediaProfileId = useWatch({control, name: 'id'})
    const localMediaProfileId = typeof rawLocalMediaProfileId === 'number'
        ? rawLocalMediaProfileId
        : null
    const canonicalTemplate = useMemo(
        () => renderCompactOutputTemplate(parseOutputTemplate(template, 'compact')),
        [template],
    )
    const pathHasLeadingSpace = useMemo(
        () => hasLeadingPathPartSpace(parseOutputTemplate(canonicalTemplate, 'compact')),
        [canonicalTemplate],
    )

    useEffect(() => {
        if (canonicalTemplate === template) return
        form.setValue('outputTemplate', canonicalTemplate, {
            shouldDirty: false,
            shouldTouch: false,
            shouldValidate: false,
        })
    }, [canonicalTemplate, form, template])

    const [sourceSearch, setSourceSearch] = useState('')
    const [selectedSource, setSelectedSource] = useState<LocalMediaProfileTemplateSource | null>(null)
    const [testValues, setTestValues] = useState<Record<string, string>>({})
    const [testValuesExpanded, setTestValuesExpanded] = useState(false)
    // While a collection is added, its own newest episodes are the examples, and the preview starts on one.
    const collectionExamples = useCollectionExamples()
    const exampleSources = useMemo(
        () => mode === 'collection' ? collectionExamples?.sources ?? NO_SOURCES : NO_SOURCES,
        [collectionExamples?.sources, mode],
    )
    const chosenSource = useRef(false)
    const sourceQuery = useLocalMediaProfileTemplateSources(mode, {
        collectionScope,
        search: sourceSearch,
        anchorSourceId: isExampleSource(selectedSource) ? undefined : selectedSource?.id,
        siteKeys,
    })
    // Opened from a collection's page, the first example is always one of that collection's episodes.
    const {collectionId: fitCollectionId} = useProfileFit('collection')
    const randomCollectionSourceQuery = useRandomCollectionTemplateSource(
        collectionScope, mode === 'collection', localMediaProfileId, siteKeys, fitCollectionId,
    )
    const variableQuery = useLocalMediaProfileTemplateVariables(mode)
    const customVariables = (variableQuery.data ?? []) as OutputTemplateVariable[]
    const variables = useMemo(
        () => getOutputTemplateVariables(mode, customVariables, collectionScope),
        [customVariables, mode, collectionScope],
    )
    const metadataNames = useMemo(() => new Set(customVariables.map(({name}) => name)), [customVariables])
    const referenceVariables = useMemo(
        () => variables.filter(({name}) => (
            !metadataNames.has(name) && (mode !== 'collection' || !BUILT_IN_INDEXING_VALUES.has(name))
        )),
        [metadataNames, mode, variables],
    )
    const builtInIndexEntries = useMemo(
        () => variables.filter(({name}) => BUILT_IN_INDEXING_VALUES.has(name)).map(referenceEntry),
        [variables],
    )
    const customIndexEntries: ReferenceEntry[] = (indexingValues as IndexingValueEntry[]).map(({key, name, keepNumbers}) => ({
        code: `'${key}' | custom_index`,
        insert: `{{ '${key}' | custom_index }}`,
        description: keepNumbers ? `${name}. Keeps the numbers it gave out.` : name,
    }))
    const metadataEntries = useMemo(
        () => variables.filter(({name}) => metadataNames.has(name)).map(referenceEntry),
        [metadataNames, variables],
    )
    const [referenceOpen, setReferenceOpen] = useState(false)
    const closeReference = useCallback(() => setReferenceOpen(false), [])
    const editorView = useRef<EditorView | null>(null)
    const insertIntoTemplate = useCallback((text: string) => {
        const view = editorView.current
        if (!view) return
        const {main} = view.state.selection
        if (main.empty && main.head === 0 && view.state.doc.length > 0) {
            // The cursor was never placed, so add to the end of the template, before its .ext.
            const doc = view.state.doc.toString()
            const end = doc.endsWith('.ext') ? doc.length - '.ext'.length : doc.length
            view.dispatch({changes: {from: end, insert: text}, selection: {anchor: end + text.length}, scrollIntoView: true})
        } else {
            view.dispatch(view.state.replaceSelection(text), {scrollIntoView: true})
        }
        // On a phone the reference covers the editor, so close it to show where the text went.
        if (window.matchMedia(SHEET_QUERY).matches) setReferenceOpen(false)
        else view.focus()
    }, [])
    const [usedVariableNames, setUsedVariableNames] = useState<string[]>([])
    const [provisionalIndexingValueNames, setProvisionalIndexingValueNames] = useState<string[]>([])
    const [replacedTyped, setReplacedTyped] = useState<{mode: string, characters: string[]}>({mode: '', characters: []})
    const [shortenedNames, setShortenedNames] = useState<string[]>([])
    const usedVariables = useMemo(
        () => {
            const used = new Set(usedVariableNames)
            return variables.filter(({name}) => used.has(name))
        },
        [usedVariableNames, variables],
    )
    const usedVariablesKey = usedVariables.map(({name}) => name).join('|')
    const missingMetadataVariables = useMemo(() => {
        const prefix = mode === 'video' ? 'meta_movie_' : 'meta_collection_'
        const available = new Set(customVariables.map(({name}) => name))
        return [...new Set(
            usedVariableNames.filter((name) => name.startsWith(prefix) && !available.has(name)),
        )].sort()
    }, [customVariables, mode, usedVariableNames])
    const missingMetadataFields = useMemo(
        () => missingMetadataVariables.map((name) => name.slice('meta_collection_'.length)),
        [missingMetadataVariables],
    )

    const completions = useJinjaCompletions(variables, mode === 'collection')
    const editorExtensions = useMemo(() => [...templateEditorExtensions, ...completions], [completions])

    const sources = useMemo(() => {
        const byId = new Map<string, LocalMediaProfileTemplateSource>()
        const search = sourceSearch.trim().toLowerCase()
        for (const source of exampleSources) {
            if (!search || source.label.toLowerCase().includes(search)) byId.set(source.id, source)
        }
        for (const page of sourceQuery.data?.pages ?? []) {
            for (const source of page.items) {
                if (!byId.has(source.id)) byId.set(source.id, source)
            }
        }
        return [...byId.values()]
    }, [exampleSources, sourceQuery.data, sourceSearch])
    useEffect(() => {
        // The examples usually arrive before this step; when they come later, they still replace an example nobody chose.
        if (chosenSource.current || !exampleSources.length || isExampleSource(selectedSource)) return
        const example = exampleSources[Math.floor(Math.random() * exampleSources.length)]
        setSelectedSource(example)
        setTestValues({...example.values})
    }, [exampleSources, selectedSource])
    useEffect(() => {
        setSelectedSource(null)
        setTestValues({})
        setSourceSearch('')
    }, [mode, collectionScope, siteKeysKey])

    useEffect(() => {
        if (selectedSource) return
        if (mode === 'collection') {
            if (randomCollectionSourceQuery.isLoading) return
            if (randomCollectionSourceQuery.data) {
                setSelectedSource(randomCollectionSourceQuery.data)
                setTestValues({...randomCollectionSourceQuery.data.values})
                return
            }
        }
        if (!sources.length) return
        setSelectedSource(sources[0])
        setTestValues({...sources[0].values})
    }, [
        mode,
        randomCollectionSourceQuery.data,
        randomCollectionSourceQuery.isLoading,
        selectedSource,
        sources,
    ])

    useEffect(() => {
        setTestValues((current) => {
            const next = {...current}
            let changed = false
            for (const {name} of usedVariables) {
                if (!(name in next)) {
                    next[name] = selectedSource?.values[name] ?? ''
                    changed = true
                }
            }
            return changed ? next : current
        })
    }, [selectedSource, usedVariablesKey])

    const preview = useLocalMediaProfilePreview(template && selectedSource && filenameRestrictionMode ? {
        type: mode,
        outputTemplate: template,
        preferredFormat,
        filenameRestrictionMode,
        values: testValues,
        sourceId: selectedSource.id,
        localMediaProfileId: mode === 'collection' ? localMediaProfileId : null,
        indexingValues: mode === 'collection' ? indexingValues : null,
        ...(mode === 'collection' && setExampleEpisode ? {
            episodeTitleTemplate: episodeTitleTemplate || null,
            episodeDescriptionTemplate: episodeDescriptionTemplate || null,
        } : {}),
    } : null)
    const exampleLabel = selectedSource?.label ?? null
    useEffect(() => {
        setExampleEpisode?.({label: exampleLabel, metadata: preview.result?.metadata ?? null, loading: preview.loading})
    }, [exampleLabel, preview.loading, preview.result, setExampleEpisode])
    const previewPath = preview.result?.output.outputPath ?? ''
    // Only an example of the collection being added tells its root: an episode of another collection has its own.
    const collectionRootPath = isExampleSource(selectedSource) ? preview.result?.collectionRoot?.path : null
    useEffect(() => {
        if (collectionRootPath) onCollectionRoot?.(collectionRootPath)
    }, [collectionRootPath, onCollectionRoot])
    // An example of a collection that is not saved yet cannot know its custom indexes, nor the
    // numbers VODLoft counts from the oldest episode; the preview shows their names instead.
    const unsavedNames = useMemo(() => {
        if (!isExampleSource(selectedSource)) return []
        const output = preview.result?.output
        const pending = new Set(selectedSource?.pending ?? [])
        return [...new Set([
            ...(output?.usedIndexingValues ?? []).filter((name) => !(output?.missingIndexingValues ?? []).includes(name)),
            ...(output?.usedVariables ?? []).filter((name) => pending.has(name)),
        ])].sort()
    }, [preview.result, selectedSource])
    const previewError = preview.error || preview.result?.output.error || ''
    const previewLoading = preview.loading
    const previewIndicatorLoading = selectedSource
        ? previewLoading
        : sourceQuery.isLoading || (mode === 'collection' && randomCollectionSourceQuery.isLoading)

    useEffect(() => {
        // Keep editable controls mounted while the shared request is pending.
        if (preview.loading) return
        const output = preview.result?.output
        setUsedVariableNames(output?.usedVariables ?? [])
        setProvisionalIndexingValueNames(output?.provisionalIndexingValues ?? [])
        setReplacedTyped(output?.outputPath ? {
            mode: output.filenameMode,
            characters: output.replacedTypedCharacters,
        } : {mode: '', characters: []})
        setShortenedNames(output?.outputPath ? output.shortenedNames : [])
    }, [preview.loading, preview.result])

    function chooseSource(source: LocalMediaProfileTemplateSource) {
        chosenSource.current = true
        setSelectedSource(source)
        setTestValues({...source.values})
    }

    return (
        <>
            {!readOnly && <Locked reason={demoLock('outputPaths')}><OutputTemplateStartFields form={form} mode={mode} isCreating={isCreating}/></Locked>}
            <div className="form-row output-template-field">
                <section className="template-workbench" aria-labelledby="template-editor-heading">
                    <div className="template-editor-heading">
                        <div>
                            <label id="template-editor-heading" htmlFor={readOnly ? undefined : 'mp-path'}>Output path template</label>
                            {readOnly
                                ? <p id="mp-path-help">Read only. Edit the media profile to change it.</p>
                                : <p id="mp-path-help">Type <code>{'{{'}</code> for variables or <code>{'{%'}</code> for Jinja statements.</p>}
                        </div>
                        <div className="template-editor-heading__actions">
                            <button
                                type="button"
                                className={`btn btn-small template-reference-toggle${referenceOpen ? ' is-active' : ''}`}
                                aria-expanded={referenceOpen}
                                onClick={() => setReferenceOpen((open) => !open)}
                            >
                                {referenceOpen ? 'Hide reference' : 'Reference'}
                            </button>
                            <span className="template-language-badge">Jinja</span>
                        </div>
                    </div>
                    {readOnly ? (
                        <OpaqueOutputTemplateCode source={template} sourceMode="compact" label="Output path template"/>
                    ) : (
                        <Locked reason={demoLock('outputPaths')}>
                        <Controller
                            control={control}
                            name="outputTemplate"
                            render={({field}) => (
                                <TemplateCodeEditor
                                    value={field.value ?? ''}
                                    placeholder={placeholder}
                                    extensions={editorExtensions}
                                    invalid={!!errors.outputTemplate}
                                    onChange={(value) => {
                                        field.onChange(value)
                                        form.clearErrors('outputTemplate')
                                    }}
                                    onBlur={field.onBlur}
                                    onCreateEditor={(view) => { editorView.current = view }}
                                />
                            )}
                        />
                        </Locked>
                    )}
                    {errors.outputTemplate && (
                        <div id="mp-path-error" className="error" role="alert" aria-live="polite">
                            {String(errors.outputTemplate.message)}
                        </div>
                    )}
                    {mode === 'collection' && !readOnly && <IndexingValuesError form={form}/>}
                    {!readOnly && <Locked reason={demoLock('outputPaths')}><FilenameModeField form={form}/></Locked>}
                    {variableQuery.isError && (
                        <div className="error" role="alert">
                            Custom metadata fields could not be loaded. Try refreshing the page.
                        </div>
                    )}
                    {missingMetadataVariables.length > 0 && (
                        <div className="template-metadata-warning template-warning" role="status">
                            <p>
                                {missingMetadataVariables.length === 1 ? 'Custom metadata field ' : 'Custom metadata fields '}
                                {missingMetadataVariables.map((name, index) => (
                                    <span key={name}>
                                    {index > 0 ? ', ' : ''}<code>{`{{\u00a0${name}\u00a0}}`}</code>
                                </span>
                                ))}
                                {missingMetadataVariables.length === 1 ? ' does' : ' do'} not exist yet and will render as empty.
                            </p>
                            {mode === 'collection' && !readOnly && (
                                <MetadataValuesEditorButton
                                    collectionScope={collectionScope}
                                    siteKeys={siteKeys}
                                    addFields={missingMetadataFields}
                                    className="btn btn-secondary template-warning-action"
                                    label={missingMetadataVariables.length === 1 ? 'Add metadata field' : 'Add metadata fields'}
                                />
                            )}
                        </div>
                    )}
                    {mode === 'collection' && !readOnly && (
                        <CustomIndexAdvisories
                            template={template}
                            indexingValues={indexingValues}
                            form={form}
                            onApply={(value) => {
                                form.clearErrors('outputTemplate')
                                form.setValue('outputTemplate', value, {
                                    shouldDirty: true,
                                    shouldTouch: true,
                                    shouldValidate: true,
                                })
                            }}
                        />
                    )}
                    {provisionalIndexingValueNames.length > 0 && (
                        <div className="template-preview-status" role="status">
                            {provisionalIndexingValueNames.length === 1 ? 'Indexing Value ' : 'Indexing Values '}
                            {provisionalIndexingValueNames.map((name, index) => (
                                <span key={name}>
                                {index > 0 ? ', ' : ''}<code>{name}</code>
                            </span>
                            ))}
                            {provisionalIndexingValueNames.length === 1 ? ' is' : ' are'} simulated from the current draft. Previewing does not save
                            an assignment.
                        </div>
                    )}
                    {unsavedNames.length > 0 && (
                        <div className="template-preview-status" role="status">
                            This collection is not saved yet, so the example shows
                            {' '}{unsavedNames.map((name, index) => (
                                <span key={name}>{index > 0 ? ', ' : ''}<code>[{name}]</code></span>
                            ))}{' '}
                            by name. VODLoft numbers {unsavedNames.length === 1 ? 'it' : 'them'} from all of the
                            collection's episodes once it is saved.
                        </div>
                    )}
                    {replacedTyped.characters.length > 0 && (
                        <div className="template-metadata-warning" role="status">
                            In {FILENAME_MODE_NAMES[replacedTyped.mode] ?? replacedTyped.mode} file name mode, the typed
                            {' '}{replacedTyped.characters.map((char, index) => (
                                <span key={char}>{index > 0 ? ' ' : ''}<code>{describeTypedCharacter(char)}</code></span>
                            ))}
                            {' '}will be replaced in file names. The preview shows the result.
                        </div>
                    )}
                    {shortenedNames.length > 0 && (
                        <div className="template-metadata-warning" role="status">
                            {shortenedNames.length === 1 ? 'A name is' : `${shortenedNames.length} names are`} too
                            long for the file system, which allows 255 bytes per file or folder name. VODLoft shortens
                            the values the template fills in, and leaves room for subtitle and NFO files beside the
                            media. The preview shows the result.
                        </div>
                    )}
                    {pathHasLeadingSpace && (
                        <div className="template-metadata-warning" role="status">
                            One or more path parts begins with a space. This is usually not intentional.
                        </div>
                    )}

                    <div className="template-workbench-divider"/>
                    <div className="template-preview-area">
                        <div className="template-playground-heading">
                            <div>
                                <h3 id="template-preview-heading">Example output</h3>
                                <p>{readOnly ? `Pick ${sourceLabel === 'Example track' ? 'a track' : sourceLabel === 'Example music video' ? 'a music video' : 'an episode'} to see where its file would go.` : 'Try different values here. Your profile is not changed.'}</p>
                            </div>
                            <label className="template-source-label" htmlFor="template-example-source">
                                <span>{sourceLabel}</span>
                                <TemplateSourceSelect
                                    mode={mode}
                                    label={sourceLabel}
                                    sources={sources}
                                    selectedSource={selectedSource}
                                    isLoading={
                                        sourceQuery.isLoading
                                        || sourceQuery.isFetchingNextPage
                                        || sourceQuery.isFetchingPreviousPage
                                        || (mode === 'collection' && !selectedSource && randomCollectionSourceQuery.isLoading)
                                    }
                                    hasMore={sourceQuery.hasNextPage ?? false}
                                    hasPrevious={sourceQuery.hasPreviousPage ?? false}
                                    onChange={chooseSource}
                                    onSearchChange={setSourceSearch}
                                    onLoadMore={() => void sourceQuery.fetchNextPage()}
                                    onLoadPrevious={() => void sourceQuery.fetchPreviousPage()}
                                />
                            </label>
                        </div>

                        {preview.simulatingCustomIndexes && (
                            <span className="template-preview-status">
                                <strong>Calculating simulated Custom Index…</strong>{' '}
                                This preview needs to recalculate index assignments and may take longer than normal.
                            </span>
                        )}
                        {sourceQuery.isError && (
                            <p className="error" role="alert">Examples could not be loaded. Try refreshing the page.</p>
                        )}
                        {selectedSource?.fallback && (
                            <p className="template-preview-status">No {({collection: 'episodes', video: 'videos or movies'} as const)[mode]} found yet, so example values are
                                being used.</p>
                        )}

                        <div className={`template-preview-output${previewError ? ' has-error' : ''}`} aria-live="polite">
                            <span className="template-preview-output-label">Path</span>
                            {previewIndicatorLoading && <PreviewLoadingIndicator/>}

                            {!selectedSource && sourceQuery.isLoading
                                ? <code>Loading example source</code>
                                : previewError
                                    ? <span className="error">{previewError}</span>
                                    : previewPath
                                        ? <PreviewPath path={previewPath}/>
                                        : <code>{previewLoading ? 'Rendering…' : 'Add a variable to preview this path.'}</code>
                            }
                        </div>

                        {mode === 'collection' && <CollectionRootNote preview={preview}/>}

                        <div className="template-test-values">
                            {!testValuesExpanded && (
                                <>
                                    <span className="template-preview-live-note">Preview updates as you type</span>
                                    <button
                                        type="button"
                                        className="btn btn-small template-test-values-toggle"
                                        aria-expanded={false}
                                        aria-controls="template-test-values-fields"
                                        onClick={() => setTestValuesExpanded(true)}
                                    >
                                        Test different values
                                    </button>
                                </>
                            )}
                            {testValuesExpanded && (
                                <div id="template-test-values-fields" className="template-test-values-content">
                                    <div className="template-test-values-heading">
                                        <h4>Test values</h4>
                                        <div className="template-test-values-actions">
                                            {selectedSource && usedVariables.length > 0 && (
                                                <button
                                                    type="button"
                                                    className="btn btn-small"
                                                    onClick={() => setTestValues({...selectedSource.values})}
                                                >
                                                    Reset values
                                                </button>
                                            )}
                                            <button
                                                type="button"
                                                className="btn btn-small"
                                                aria-expanded={true}
                                                aria-controls="template-test-values-fields"
                                                onClick={() => setTestValuesExpanded(false)}
                                            >
                                                Hide test values
                                            </button>
                                        </div>
                                    </div>
                                    {usedVariables.length === 0 ? (
                                        <p className="template-preview-status">Variables you add to the template will appear here automatically.</p>
                                    ) : (
                                        <div className="template-test-values-grid">
                                            {usedVariables.map((variable) => (
                                                <label key={variable.name}>
                                                    <span><code>{`{{\u00a0${variable.name}\u00a0}}`}</code> <small>{variable.description}</small></span>
                                                    <input
                                                        className="input"
                                                        type="text"
                                                        value={testValues[variable.name] ?? ''}
                                                        onChange={(event) => setTestValues((current) => ({
                                                            ...current,
                                                            [variable.name]: event.target.value,
                                                        }))}
                                                    />
                                                </label>
                                            ))}
                                        </div>
                                    )}
                                </div>
                            )}
                        </div>
                    </div>
                </section>

                {referenceOpen && (
                    <TemplateReference
                        mode={mode}
                        variables={referenceVariables}
                        builtInIndexes={mode === 'collection' ? builtInIndexEntries : []}
                        customIndexes={customIndexEntries}
                        metadata={metadataEntries}
                        onInsert={readOnly ? undefined : insertIntoTemplate}
                        indexingValuesButton={mode === 'collection' && !readOnly ? <IndexingValuesEditorButton form={form}/> : undefined}
                        metadataValuesButton={mode === 'collection' && !readOnly
                            ? <MetadataValuesEditorButton collectionScope={collectionScope} siteKeys={siteKeys}/>
                            : undefined}
                        onClose={closeReference}
                    />
                )}
            </div>
        </>
    )
}
