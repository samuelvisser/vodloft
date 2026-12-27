import {zodResolver} from '@hookform/resolvers/zod'
import {LockedArea} from '../components/common/Locked'
import {demoLock} from '../lib/publicConfig'
import {can, type Area} from '../lib/access'
import {useQueryClient} from '@tanstack/react-query'
import {useCallback, useEffect, useMemo, useRef, useState} from 'react'
import {useLocation, useNavigate, useSearchParams} from 'react-router-dom'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import type {IconProp} from '@fortawesome/fontawesome-svg-core'
import {type FieldErrors, type FieldPath, useForm} from 'react-hook-form'
import toast from '../lib/toast'

import AdvancedSettingsTab from '../components/Settings/AdvancedSettingsTab'
import AutomationSettingsTab from '../components/Settings/AutomationSettingsTab'
import DownloadsSettingsTab from '../components/Settings/DownloadsSettingsTab'
import GeneralSettingsTab from '../components/Settings/GeneralSettingsTab'
import QuickDownloadSettingsTab from '../components/Settings/QuickDownloadSettingsTab'
import SourcesSettingsTab from '../components/Settings/SourcesSettingsTab'
import UsersSettingsTab from '../components/Users/UsersSettingsTab'
import MessagesActionsSettingsTab from '../components/Notifications/MessagesActionsSettingsTab'
import ImportSettingsTab from '../components/Import/ImportSettingsTab'
import {SettingsLoading} from '../components/Settings/SettingsControls'
import type {SettingsErrorPath} from '../components/Settings/SettingsTabTypes'
import {saveSettingsRequest, useSettings} from '../lib/settings'
import {
    SETTINGS_FIELD_PATHS,
    SettingsFormSchema,
    type SettingsFieldPath,
    type SettingsRead,
    SettingsReadSchema,
    SettingsServerErrors,
    type SettingsValues,
} from '../types/schemas/settings'
import {buildServerAwareSubmit} from '../utils/buildServerAwareSubmit'
import {clearFormDraft, loadFormDraft, saveFormDraft} from '../components/FormDraft/formDraft'
import UnsavedChangesBar from '../components/FormDraft/UnsavedChangesBar'
import './SettingsPage.css'
import './SettingsEnvironmentOverrides.css'
import {useDocumentTitle} from '../lib/useDocumentTitle'
import {useNarrow} from '../lib/useNarrow'
import {faIcon} from '../icons/faIcon'


type SettingsTab = 'general' | 'downloads' | 'quick-download' | 'automation' | 'notifications' | 'sources' | 'users' | 'import' | 'advanced'

type SettingsTabDefinition = {
    id: SettingsTab
    label: string
    description: string
    /** Shown beside the section in the list a phone opens Settings on. */
    icon: IconProp
    /** Only shown to people who may also manage this area. */
    area?: Area
}

const SETTINGS_TABS: SettingsTabDefinition[] = [
    {id: 'general', icon: faIcon('fass', 'gear'), label: 'General', description: 'Application behaviour and sessions'},
    {id: 'downloads', icon: faIcon('fass', 'circle-down'), label: 'Downloads', description: 'Storage, naming, processing and verification'},
    {id: 'quick-download', icon: faIcon('fass', 'bolt'), label: 'Quick download', description: 'Defaults, housekeeping and rules for quick downloads'},
    {id: 'automation', icon: faIcon('fass', 'clock'), label: 'Automation', description: 'Scheduler and episode monitoring'},
    {id: 'notifications', icon: faIcon('fass', 'bell'), label: 'Messages and actions', description: 'Notifications, media server refreshes, webhooks and scripts', area: 'settings'},
    {id: 'sources', icon: faIcon('fass', 'globe'), label: 'Sites', description: 'Sign-ins, API keys and how each site is fetched', area: 'sources'},
    {id: 'users', icon: faIcon('fass', 'user-group'), label: 'Users', description: 'Who may sign in, and what they may do', area: 'users'},
    {id: 'import', icon: faIcon('fass', 'file-import'), label: 'Import', description: 'Bring over Pinchflat or ytdl-sub', area: 'users'},
    {id: 'advanced', icon: faIcon('fass', 'screwdriver-wrench'), label: 'Advanced', description: 'Encryption files and configuration details'},
]

/** Matches the phone layout in SettingsPage.css. */
const PHONE_QUERY = '(max-width: 680px)'

const SETTINGS_SERVER_FIELD_ALIASES: Record<string, string> = Object.fromEntries(
    SETTINGS_FIELD_PATHS.map((path) => [`values.${path}`, path]),
)

// Unsaved settings are kept in this browser, setting by setting, so a reload does not lose them.
const DRAFT_KEY = 'settingsDraft'
const DRAFT_SCHEMA_VERSION = 'settings-v1'
// A secret is never written to browser storage.
const NOT_KEPT_IN_DRAFT: ReadonlySet<SettingsFieldPath> = new Set<SettingsFieldPath>(['movieMetadata.tmdbReadAccessToken'])
type SettingsDraft = Partial<Record<SettingsFieldPath, unknown>>

function withValueAtPath(values: SettingsValues, path: SettingsFieldPath, value: unknown): void {
    const segments = path.split('.')
    let current = values as unknown as Record<string, unknown>
    for (const segment of segments.slice(0, -1)) {
        if (current[segment] === null || typeof current[segment] !== 'object') current[segment] = {}
        current = current[segment] as Record<string, unknown>
    }
    current[segments[segments.length - 1]] = value
}

function cloneSettings(values: SettingsValues): SettingsValues {
    return structuredClone(values)
}

function valueAtPath(values: SettingsValues, path: SettingsFieldPath): unknown {
    let current: unknown = values
    for (const segment of path.split('.')) {
        if (current === null || typeof current !== 'object') return undefined
        current = (current as Record<string, unknown>)[segment]
    }
    return current
}

/** A setting as config.yml holds it: a mapping without the parts that are left unset. */
function canonical(value: unknown): unknown {
    if (Array.isArray(value)) return value.map(canonical)
    if (value === null || typeof value !== 'object') return value
    const entries = Object.entries(value)
        .map(([key, item]) => [key, canonical(item)] as const)
        .filter(([, item]) => item !== null && item !== undefined
            && !(typeof item === 'object' && !Array.isArray(item) && !Object.keys(item).length))
        .sort(([first], [second]) => first.localeCompare(second))
    return Object.fromEntries(entries)
}

function sameSetting(first: unknown, second: unknown): boolean {
    if (Object.is(first, second)) return true
    if (typeof first !== 'object' || typeof second !== 'object') return false
    return JSON.stringify(canonical(first)) === JSON.stringify(canonical(second))
}

function errorAtPath(errors: FieldErrors<SettingsValues>, path: SettingsErrorPath): string | undefined {
    let current: unknown = errors
    for (const segment of path.split('.')) {
        if (current === null || typeof current !== 'object') return undefined
        current = (current as Record<string, unknown>)[segment]
    }

    if (current === null || typeof current !== 'object') return undefined
    const message = (current as {message?: unknown}).message
    return typeof message === 'string' ? message : undefined
}

export default function SettingsPage() {
    useDocumentTitle('Settings')
    const settingsQuery = useSettings()
    const queryClient = useQueryClient()
    const [params, setParams] = useSearchParams()
    const [baseline, setBaseline] = useState<SettingsValues | null>(null)
    const navigate = useNavigate()
    const location = useLocation()
    // A phone opens Settings on a list of its sections, and each section on its own page.
    const phone = useNarrow(PHONE_QUERY)
    const tabs = SETTINGS_TABS.filter((tab) => !tab.area || can(tab.area, 'manage'))
    const chosenTab = tabs.find((tab) => tab.id === params.get('tab'))
    const activeTab = chosenTab?.id ?? 'general'
    const showSectionList = phone && !chosenTab

    const chooseTab = (tab: SettingsTab) => {
        setParams({tab}, {replace: true})
    }
    const openSection = (tab: SettingsTab) => {
        // Pushed, so the phone's own back gesture returns to the list.
        setParams({tab}, {state: {fromSectionList: true}})
        window.scrollTo({top: 0})
    }
    const backToSectionList = () => {
        if ((location.state as {fromSectionList?: boolean} | null)?.fromSectionList) navigate(-1)
        else setParams({}, {replace: true})
    }

    const form = useForm<SettingsValues>({
        resolver: zodResolver(SettingsFormSchema),
        mode: 'onSubmit',
        reValidateMode: 'onChange',
        shouldFocusError: true,
    })
    const {
        formState: {errors, isSubmitted, isSubmitting},
        getValues,
        reset,
        setValue,
        watch,
    } = form
    const draft = watch()
    // Only the first load says the changes were restored; a later load keeps them without saying so again.
    const draftChecked = useRef(false)
    const [restoredDraft, setRestoredDraft] = useState(false)

    useEffect(() => {
        if (!settingsQuery.data) return
        const values = cloneSettings(settingsQuery.data.values)
        const kept = loadFormDraft<SettingsDraft>(DRAFT_KEY, DRAFT_SCHEMA_VERSION) ?? {}
        const restored = cloneSettings(values)
        let restoredAny = false
        for (const path of SETTINGS_FIELD_PATHS) {
            if (!(path in kept) || NOT_KEPT_IN_DRAFT.has(path)) continue
            if (sameSetting(kept[path], valueAtPath(values, path))) continue
            withValueAtPath(restored, path, kept[path])
            restoredAny = true
        }
        reset(restored)
        setBaseline(cloneSettings(values))
        if (!draftChecked.current) {
            draftChecked.current = true
            setRestoredDraft(restoredAny)
        }
    }, [reset, settingsQuery.data])

    const updateDraft = useCallback((mutator: (next: SettingsValues) => void) => {
        const current = cloneSettings(getValues())
        const next = cloneSettings(current)
        mutator(next)

        for (const path of SETTINGS_FIELD_PATHS) {
            const currentValue = valueAtPath(current, path)
            const nextValue = valueAtPath(next, path)
            if (sameSetting(currentValue, nextValue)) continue

            setValue(path as FieldPath<SettingsValues>, nextValue as never, {
                shouldDirty: true,
                shouldValidate: isSubmitted,
            })
        }
    }, [getValues, isSubmitted, setValue])

    const dirtyFields = useMemo<SettingsFieldPath[]>(() => {
        if (!baseline) return []
        return SETTINGS_FIELD_PATHS.filter(
            (path) => !sameSetting(valueAtPath(draft, path), valueAtPath(baseline, path)),
        )
    }, [draft, baseline])
    const isDirty = dirtyFields.length > 0

    useEffect(() => {
        if (!baseline) return
        const kept = Object.fromEntries(dirtyFields
            .filter((path) => !NOT_KEPT_IN_DRAFT.has(path))
            .map((path) => [path, valueAtPath(draft, path)]))
        if (Object.keys(kept).length) saveFormDraft<SettingsDraft>(DRAFT_KEY, DRAFT_SCHEMA_VERSION, kept)
        else clearFormDraft(DRAFT_KEY)
        if (!isDirty) setRestoredDraft(false)
    }, [baseline, dirtyFields, draft, isDirty])

    useEffect(() => {
        if (!isDirty) return

        const warnBeforeUnload = (event: BeforeUnloadEvent) => {
            event.preventDefault()
            event.returnValue = ''
        }
        window.addEventListener('beforeunload', warnBeforeUnload)
        return () => window.removeEventListener('beforeunload', warnBeforeUnload)
    }, [isDirty])

    const environmentVariableFor = useCallback((path: SettingsFieldPath): string | undefined => {
        return settingsQuery.data?.environmentOverrides[path]
    }, [settingsQuery.data?.environmentOverrides])

    const errorFor = useCallback((path: SettingsErrorPath): string | undefined => {
        const formError = errorAtPath(errors, path)
        if (formError) return formError
        if ((dirtyFields as string[]).includes(path)) return undefined
        return settingsQuery.data?.validationIssues.find((issue) => issue.field === path)?.message
    }, [dirtyFields, errors, settingsQuery.data?.validationIssues])

    const isFieldExplicit = useCallback((path: SettingsFieldPath): boolean => {
        return settingsQuery.data?.configuredFields.includes(path) === true
            || settingsQuery.data?.environmentOverrides[path] !== undefined
    }, [settingsQuery.data?.configuredFields, settingsQuery.data?.environmentOverrides])

    const isFieldDirty = useCallback((path: SettingsFieldPath): boolean => (
        dirtyFields.includes(path)
    ), [dirtyFields])

    const submit = buildServerAwareSubmit<SettingsValues, SettingsValues, SettingsRead>(
        form,
        (values) => saveSettingsRequest({values, changedFields: dirtyFields}),
        {
            successStatuses: [200],
            parseSuccess: async (response) => SettingsReadSchema.parse(await response.json()),
            fieldAlias: {...SETTINGS_SERVER_FIELD_ALIASES},
            mapMessage: SettingsServerErrors,
            rootOnFieldErrors: true,
            onSuccess: (settings) => {
                queryClient.setQueryData(['settings'], settings)
                toast.success('Settings saved to config.yml')
            },
        },
    )

    const discardChanges = () => {
        if (baseline) reset(cloneSettings(baseline))
    }

    if (settingsQuery.isError) {
        return (
            <section className="view settings-page" aria-labelledby="settings-title">
                <h1 id="settings-title">Settings</h1>
                <div className="settings-error" role="alert">
                    <h2>Settings could not be loaded</h2>
                    <p>{settingsQuery.error.message}</p>
                    <button className="btn btn-primary" type="button" onClick={() => void settingsQuery.refetch()}>
                        Try again
                    </button>
                </div>
            </section>
        )
    }

    if (settingsQuery.isLoading || !baseline || !settingsQuery.data) {
        return (
            <section className="view settings-page" aria-labelledby="settings-title">
                <SettingsLoading />
            </section>
        )
    }

    const updatedAt = settingsQuery.data.updatedAt
    const tabProps = {
        draft,
        updateDraft,
        environmentVariableFor,
        errorFor,
        isFieldExplicit,
        isFieldDirty,
        downloadStorage: settingsQuery.data.downloadStorage,
    }

    return (
        <section className="view settings-page" aria-labelledby="settings-title">
            {phone && chosenTab ? (
                <div className="settings-page__heading settings-page__heading--section">
                    <div>
                        <button className="settings-back" type="button" onClick={backToSectionList}>
                            <FontAwesomeIcon icon={faIcon('fass', 'chevron-left')} />
                            Settings
                        </button>
                        <h1 id="settings-title">{chosenTab.label}</h1>
                        <p>{chosenTab.description}</p>
                    </div>
                </div>
            ) : (
                <div className="settings-page__heading">
                    <div>
                        <h1 id="settings-title">Settings</h1>
                        <p>Configure how VODLoft downloads, monitors and serves your media.</p>
                    </div>
                    <div className="settings-source-status" aria-live="polite">
                        <span className="settings-source-badge is-active">config.yml</span>
                        {updatedAt ? <small>Modified {updatedAt.toLocaleString()}</small> : null}
                    </div>
                </div>
            )}

            <div>
                {settingsQuery.data.validationIssues.length > 0 ? (
                    <div className="settings-validation-issues" role="alert">
                        <strong>Configuration needs attention</strong>
                        <p>
                            VODLoft found settings validation problems during startup. Invalid automatic schedules
                            were not started. Correct the source shown below, then restart VODLoft to restore those schedules.
                        </p>
                        <ul>
                            {settingsQuery.data.validationIssues.map((issue) => (
                                <li key={`${issue.field}:${issue.code}`}>
                                    <span>{issue.message}</span>
                                    <small>Source: <code>{issue.source}</code></small>
                                </li>
                            ))}
                        </ul>
                    </div>
                ) : null}

                {errors.root?.message ? (
                    <div className="form-error-card" role="alert" aria-live="polite">
                        {String(errors.root.message)}
                    </div>
                ) : null}

                {showSectionList ? (
                    <nav className="settings-section-list" aria-label="Settings categories">
                        {tabs.map((tab) => (
                            <button key={tab.id} className="settings-section-list__item" type="button" onClick={() => openSection(tab.id)}>
                                <span className="settings-section-list__icon" aria-hidden="true">
                                    <FontAwesomeIcon icon={tab.icon} />
                                </span>
                                <span className="settings-section-list__text">
                                    <strong>{tab.label}</strong>
                                    <small>{tab.description}</small>
                                </span>
                                <FontAwesomeIcon className="settings-section-list__chevron" icon={faIcon('fass', 'chevron-right')} />
                            </button>
                        ))}
                    </nav>
                ) : (
                    <>
                    {phone ? null : (
                    <div className="settings-tabs" role="tablist" aria-label="Settings categories">
                        {tabs.map((tab) => (
                            <button
                                key={tab.id}
                                id={`settings-tab-${tab.id}`}
                                className={`settings-tab${activeTab === tab.id ? ' is-active' : ''}`}
                                type="button"
                                role="tab"
                                aria-selected={activeTab === tab.id}
                                aria-controls={`settings-panel-${tab.id}`}
                                onClick={() => chooseTab(tab.id)}
                            >
                                <span>{tab.label}</span>
                                <small>{tab.description}</small>
                            </button>
                        ))}
                    </div>
                    )}

                    <div
                        id={`settings-panel-${activeTab}`}
                        className="settings-panel"
                        role={phone ? 'region' : 'tabpanel'}
                        aria-labelledby={phone ? 'settings-title' : `settings-tab-${activeTab}`}
                    >
                        {/* In the demo every setting that is saved to config.yml stays as it is. */}
                        <LockedArea reason={demoLock('settings')}>
                        {activeTab === 'general' ? <GeneralSettingsTab {...tabProps} /> : null}
                        {activeTab === 'downloads' ? <DownloadsSettingsTab {...tabProps} /> : null}
                        {activeTab === 'quick-download' ? <QuickDownloadSettingsTab {...tabProps} /> : null}
                        {activeTab === 'automation' ? <AutomationSettingsTab {...tabProps} /> : null}
                        {activeTab === 'notifications' ? <MessagesActionsSettingsTab /> : null}
                        {activeTab === 'sources' ? <SourcesSettingsTab {...tabProps} /> : null}
                        {activeTab === 'users' ? <UsersSettingsTab /> : null}
                        {activeTab === 'import' ? <ImportSettingsTab /> : null}
                        {activeTab === 'advanced' ? <AdvancedSettingsTab {...tabProps} /> : null}
                        </LockedArea>
                    </div>

                    </>
                )}

                {isDirty ? (
                    <UnsavedChangesBar
                        title={restoredDraft ? 'Unsaved changes restored' : 'Unsaved changes'}
                        message={restoredDraft
                            ? `${dirtyFields.length} ${dirtyFields.length === 1 ? 'setting was' : 'settings were'} restored from changes saved in this browser. They have not been written to config.yml yet.`
                            : `${dirtyFields.length} ${dirtyFields.length === 1 ? 'setting' : 'settings'} will be written to config.yml.`}
                    >
                        <button className="btn" type="button" disabled={isSubmitting} onClick={discardChanges}>
                            Discard
                        </button>
                        <button className="btn btn-primary" type="button" disabled={isSubmitting} onClick={() => void submit()}>
                            {isSubmitting ? 'Saving…' : 'Save settings'}
                        </button>
                    </UnsavedChangesBar>
                ) : null}
            </div>
        </section>
    )
}
