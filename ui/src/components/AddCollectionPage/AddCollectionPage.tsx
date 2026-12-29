import {useEffect, useMemo, useRef, useState} from 'react'
import {getErrorMessageFromResponse} from '../../utils/helpers'
import {clearFormDraft, loadFormDraft, saveFormDraft} from '../FormDraft/formDraft'
import UnsavedChangesBar from '../FormDraft/UnsavedChangesBar'
import ChooseCollectionStep from './ChooseCollectionStep'
import CollectionActionStep, {CollectionAction} from './CollectionActionStep'
import LocalMediaProfileStep from './LocalMediaProfileStep'
import DownloadProfileStep from './DownloadProfileStep'
import StreamProfileStep from './StreamProfileStep'
import {defaultExistingFilesFolder, type ExistingFilesChoice} from './ExistingFilesFields'
import {layoutTemplate} from '../ExistingFiles/ExistingFilesSetup'

import {CollectionCreatePayloadOut, CollectionRead, CollectionCreatePayloadIn, CollectionCreatePayloadSchema} from "../../types/schemas/collection";
import {getZodDefaults} from "../../utils/defaultZod";
import {
    DownloadProfileBundleSchema, DownloadProfileBundleIn, DownloadProfileBundleOut,
    LocalMediaProfileChoiceIn,
    LocalMediaProfileChoiceOut,
    LocalMediaProfileCreateUnionSchema,
    RssStreamProfileBundleIn,
    RssStreamProfileBundleOut,
    RssStreamProfileBundleSchema,
} from "../../types/schemas/collection_as_bundle";
import {defaultEpisodeFilters} from "../../types/schemas/download_profile";
import {downloadedEpisodeTypes} from "../DownloadProfile/episodeFilters";
import {useQueryClient} from "@tanstack/react-query";
import {SeasonDetachedOut} from "../../types/schemas/season";
import {LocalMediaProfileRead} from "../../types/schemas/local_media_profile";
import {PreferredFormatReg} from "../../types/local_media_profile";
import {useCreators, useEpisodeTags, useLocalMediaProfiles, useSiteOptions} from "../../lib/queries";
import {EpisodeTagRead} from "../../types/schemas/source";
import {CollectionExamplesContext, useCollectionExamplesQuery} from "../../lib/collectionExamples";
import {apiUrl} from '../../lib/api'
import {addCollectionToCreator, lookUpCollectionCreator, setCollectionCreator} from '../../lib/queries'
import {toast} from '../../lib/toast'
import {BEHIND_LINK} from '../Creator/creatorTargets'
import {NO_CREATOR, type CreatorChoice} from './CreatorSwitch'

export type Props = {
    onCancel: () => void
    // Receives the path of the new collection's page once the collection is saved.
    onCreated: (path: string) => void
    initialUrl?: string
    /** A creator in the Library the collection is added to, such as the host whose page offered it. */
    initialCreator?: string
}

const STORAGE_KEY = 'addCollectionWizardV12'

type WizardType = 'ERROR' | 'INFO'
type WizardMessage = { text: string; type: WizardType }
type WizardStep = 1 | 2 | 3 | 4 | 5

type WizardState = {
    step: WizardStep
    action?: CollectionAction
    collection: {
        input: Partial<CollectionCreatePayloadIn>,
        submit: CollectionCreatePayloadOut | undefined,
    },
    localMediaProfile: {
        input: Partial<LocalMediaProfileChoiceIn>,
        submit: LocalMediaProfileChoiceOut | undefined,
    },
    downloadProfile: {
        input: Partial<DownloadProfileBundleIn>,
        submit: DownloadProfileBundleOut | undefined,
    }
    streamProfile: {
        input: Partial<RssStreamProfileBundleIn>,
        submit: RssStreamProfileBundleOut | undefined,
        episodeTypesManuallyChanged?: boolean,
    }
    seasons: SeasonDetachedOut[] | undefined,
    existingFiles?: ExistingFilesChoice,
    creator?: CreatorChoice,
    globalMessage?: WizardMessage | null
}

// The wizard keeps where the user is in this browser, so a reload or a look elsewhere does not lose it.
const DRAFT_SCHEMA_VERSION = 'add-collection-wizard-v13'

const loadWizardState = () => loadFormDraft<WizardState>(STORAGE_KEY, DRAFT_SCHEMA_VERSION)
const saveWizardState = (state: WizardState) => saveFormDraft(STORAGE_KEY, DRAFT_SCHEMA_VERSION, state)
const clearWizardState = () => clearFormDraft(STORAGE_KEY)

/**
 * Whether the saved wizard holds anything the user did, rather than only the first step as it opened: empty, or
 * with the collection link the wizard was opened with.
 */
const hasWizardProgress = (state: WizardState | null, initialUrl?: string) => (
    !!state && (state.step > 1 || (!initialUrl && !!state.collection.input.url?.trim()))
)

/** The settings of the profile the collection gets: the new one, or the existing one it picked. */
function chosenProfileSettings(
    choice: LocalMediaProfileChoiceOut | undefined,
    profiles: LocalMediaProfileRead[] | undefined,
): Pick<LocalMediaProfileRead, 'preferredFormat' | 'outputTemplate'> | undefined {
    if (choice?.op === 'use_existing') return profiles?.find((profile) => profile.slug === choice.slug)
    return choice
}

const defaultDownloadProfile = (episodeIdentifier?: string, tags?: EpisodeTagRead[]): Partial<DownloadProfileBundleIn> => ({
    ...getZodDefaults(DownloadProfileBundleSchema),
    filters: defaultEpisodeFilters(episodeIdentifier, tags, undefined, undefined),
})

const collectionTagsKey = (collection?: CollectionCreatePayloadOut) => (collection ? `${collection.sourceKey} ${collection.sharingUrl}` : undefined)
/** The starting filters follow the collection's Source tags and its seasons. */
const filterDefaultsKey = (collection?: CollectionCreatePayloadOut, seasons?: SeasonDetachedOut[]) => (
    collection ? `${collectionTagsKey(collection)} ${(seasons ?? []).map((season) => season.slug).join(' ')}` : undefined
)

// Each Site's settings start from what the Site offers once the stream profile step shows them.
const defaultStreamProfile = (): Partial<RssStreamProfileBundleIn> => getZodDefaults(RssStreamProfileBundleSchema)

export default function AddCollectionPage(props: Props) {
    // Starting over mounts a fresh wizard, so every step begins from its defaults again.
    const [generation, setGeneration] = useState(0)
    return (
        <AddCollectionWizard
            key={generation}
            {...props}
            onStartOver={() => {
                clearWizardState()
                setGeneration((current) => current + 1)
            }}
        />
    )
}

function AddCollectionWizard({onCancel, onCreated, initialUrl, initialCreator, onStartOver}: Props & {onStartOver: () => void}) {
    // A link that opens the wizard for a collection (?url=...) still finds the wizard as it was left for that
    // collection, so a reload keeps the user's place; for another collection it starts over.
    const [persisted] = useState(() => {
        const saved = loadWizardState()
        if (!initialUrl || saved?.collection.input.url?.trim() === initialUrl.trim()) return saved
        return null
    })
    const [showRestored, setShowRestored] = useState(() => hasWizardProgress(persisted, initialUrl))
    const [globalMessage, setGlobalMessage] = useState<WizardMessage | null>(() => persisted?.globalMessage ?? null)
    const [isFinishing, setIsFinishing] = useState(false)
    const finishingRef = useRef(false)
    const setWizardMessage = (message: string, type: WizardType) => setGlobalMessage({text: message, type})
    const qc = useQueryClient()

    const [step, setStep] = useState<WizardStep>(() => persisted?.step ?? 1)
    const previousStepRef = useRef(step)
    const [collectionAction, setCollectionAction] = useState<CollectionAction | undefined>(() => persisted?.action)

    const [collectionInput, setCollectionInput] = useState<Partial<CollectionCreatePayloadIn>>(
        () => ({
            ...(persisted?.collection.input ?? getZodDefaults(CollectionCreatePayloadSchema)),
            ...(initialUrl ? {url: initialUrl} : {}),
        }))
    const [collectionSubmit, setCollectionSubmit] = useState<CollectionCreatePayloadOut | undefined>(() => persisted?.collection.submit)

    const [localMediaProfileInput, setLocalMediaProfileInput] = useState<Partial<LocalMediaProfileChoiceIn>>(
        () => persisted?.localMediaProfile.input ?? getZodDefaults(LocalMediaProfileCreateUnionSchema))
    const [localMediaProfileSubmit, setLocalMediaProfileSubmit] = useState<LocalMediaProfileChoiceOut | undefined>(() => persisted?.localMediaProfile.submit)

    const [downloadProfileInput, setDownloadProfileInput] = useState<Partial<DownloadProfileBundleIn>>(
        () => persisted?.downloadProfile.input ?? defaultDownloadProfile(persisted?.collection.submit?.episodeIdentifier))
    const [downloadProfileSubmit, setDownloadProfileSubmit] = useState<DownloadProfileBundleOut | undefined>(() => persisted?.downloadProfile.submit)

    const [streamProfileInput, setStreamProfileInput] = useState<Partial<RssStreamProfileBundleIn>>(
        () => persisted?.streamProfile?.input ?? defaultStreamProfile())
    const [streamProfileSubmit, setStreamProfileSubmit] = useState<RssStreamProfileBundleOut | undefined>(
        () => persisted?.streamProfile?.submit)
    const [streamEpisodeTypesManuallyChanged, setStreamEpisodeTypesManuallyChanged] = useState(
        () => persisted?.streamProfile?.episodeTypesManuallyChanged ?? false
    )

    const [seasonsSubmit, setSeasonsSubmit] = useState<SeasonDetachedOut[] | undefined>(() => persisted?.seasons ?? [])
    const [creator, setCreator] = useState<CreatorChoice>(
        () => initialCreator ? {on: true, target: initialCreator} : persisted?.creator ?? NO_CREATOR,
    )
    const {data: libraryCreators} = useCreators()
    // A profile limited to chosen creators is offered for a collection joining one of them.
    const chosenCreatorId = creator.on && creator.target !== BEHIND_LINK
        ? libraryCreators?.find((other) => other.slug === creator.target)?.id ?? null
        : null
    const [existingFiles, setExistingFiles] = useState<ExistingFilesChoice>(
        () => persisted?.existingFiles ?? {enabled: false, folder: '', template: ''},
    )

    // The filters to start with come from the show's Source and seasons once the show is chosen.
    const {data: collectionEpisodeTags} = useEpisodeTags(collectionSubmit?.sourceKey, collectionSubmit?.sharingUrl)
    // Streaming is offered when the collection's Site, such as YouTube, can stream.
    const {data: collectionSite, isPending: collectionSitePending} = useSiteOptions({sourceKey: collectionSubmit?.sourceKey, url: collectionSubmit?.sharingUrl})
    const tagDefaultsAppliedFor = useRef(persisted?.downloadProfile.input ? filterDefaultsKey(persisted?.collection.submit, persisted?.seasons) : undefined)
    useEffect(() => {
        const key = filterDefaultsKey(collectionSubmit, seasonsSubmit)
        if (!collectionSubmit || !collectionEpisodeTags || !collectionSite || downloadProfileSubmit || tagDefaultsAppliedFor.current === key) return
        tagDefaultsAppliedFor.current = key
        const filters = defaultEpisodeFilters(
            collectionSubmit.episodeIdentifier, collectionEpisodeTags, seasonsSubmit, collectionSite.profileSeasons,
        )
        setDownloadProfileInput((current) => ({...current, filters}))
    }, [downloadProfileSubmit, collectionEpisodeTags, collectionSite, collectionSubmit, seasonsSubmit])

    const downloadProfileSubmitRef = useRef(downloadProfileSubmit)
    const streamProfileSubmitRef = useRef(streamProfileSubmit)

    const {data: localMediaProfiles} = useLocalMediaProfiles()
    const chosenProfile = chosenProfileSettings(localMediaProfileSubmit, localMediaProfiles)

    const wizardDownloadProfileDefaults = useMemo(() => {
        if (!chosenProfile || !downloadProfileSubmit) return []
        return [{
            preferredFormat: chosenProfile.preferredFormat,
            episodeTypes: downloadedEpisodeTypes(downloadProfileSubmit.filters),
            enabled: downloadProfileSubmit.enableProfile,
        }]
    }, [chosenProfile, downloadProfileSubmit])

    useEffect(() => {
        const previousStep = previousStepRef.current
        previousStepRef.current = step
        // Moving to another step answers the restored notice: the user carries on.
        if (step !== previousStep) setShowRestored(false)
        if (step <= previousStep) return

        // Scroll to the top of the page rather than the wizard itself, so the sticky mobile header
        // can't cover the first field of the next step.
        window.scrollTo({top: 0, behavior: 'auto'})
    }, [step])

    useEffect(() => {
        saveWizardState({
            step,
            action: collectionAction,
            collection: {input: collectionInput, submit: collectionSubmit},
            localMediaProfile: {input: localMediaProfileInput, submit: localMediaProfileSubmit},
            downloadProfile: {input: downloadProfileInput, submit: downloadProfileSubmit},
            streamProfile: {
                input: streamProfileInput,
                submit: streamProfileSubmit,
                episodeTypesManuallyChanged: streamEpisodeTypesManuallyChanged,
            },
            seasons: seasonsSubmit,
            existingFiles,
            creator,
            globalMessage,
        })
    }, [creator, existingFiles, step, collectionAction, collectionInput, collectionSubmit, localMediaProfileInput, localMediaProfileSubmit,
        downloadProfileInput, downloadProfileSubmit, streamProfileInput, streamProfileSubmit, streamEpisodeTypesManuallyChanged,
        seasonsSubmit, globalMessage])

    function handleCancel() {
        clearWizardState()
        onCancel()
    }

    async function handleFinish(actionOverride?: CollectionAction) {
        const action = actionOverride ?? collectionAction
        const collection = collectionSubmit
        const seasons = seasonsSubmit

        if (!action || !collection || !seasons) {
            setWizardMessage('The collection setup is incomplete. Please go back and complete the previous steps.', 'ERROR')
            return
        }

        let localMediaProfile: LocalMediaProfileChoiceOut | undefined
        let downloadProfile: DownloadProfileBundleOut | undefined
        let streamProfile: RssStreamProfileBundleOut | undefined

        if (action === 'download' || action === 'download-stream') {
            localMediaProfile = localMediaProfileSubmit
            if (!localMediaProfile) {
                setWizardMessage('Please complete the Media Profile step before finishing.', 'ERROR')
                return
            }
            downloadProfile = downloadProfileSubmitRef.current ?? downloadProfileSubmit
            if (!downloadProfile) {
                setWizardMessage('Please complete the Download Profile step before finishing.', 'ERROR')
                return
            }
        }

        if (action === 'stream' || action === 'download-stream') {
            streamProfile = streamProfileSubmitRef.current ?? streamProfileSubmit
            if (!streamProfile) {
                setWizardMessage('Please complete the Stream Profile step before finishing.', 'ERROR')
                return
            }
        }

        // The buttons stay disabled from here until the collection's page opens: saving, joining the creator and
        // refreshing what the Library shows all belong to adding it. Only a failure lets the user try again.
        if (finishingRef.current) return
        finishingRef.current = true
        setIsFinishing(true)
        const stopFinishing = () => {
            finishingRef.current = false
            setIsFinishing(false)
        }
        setWizardMessage('Saving collection...', 'INFO')

        const submitData = {
            collection,
            seasons,
            ...(localMediaProfile ? {localMediaProfile} : {}),
            ...(downloadProfile ? {downloadProfile} : {}),
            ...(streamProfile ? {streamProfile} : {}),
            ...(downloadProfile && existingFiles.enabled ? {
                existingFiles: {
                    folder: existingFiles.folder.trim(),
                    template: layoutTemplate(existingFiles.folder.trim(), existingFiles.template),
                },
            } : {}),
        }

        let created: CollectionRead
        try {
            const response = await fetch(`${apiUrl()}/collections/as-bundle`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                credentials: 'include',
                body: JSON.stringify(submitData),
            })

            if (response.status !== 201) {
                let {error} = await getErrorMessageFromResponse(response)
                if (response.status === 409) error = 'This collection already exists'
                setWizardMessage(error ?? `HTTP ${response.status}`, 'ERROR')
                stopFinishing()
                return
            }
            created = await response.json() as CollectionRead
        } catch {
            setWizardMessage('Network error, please try again.', 'ERROR')
            stopFinishing()
            return
        }

        if (creator.on) {
            // The collection is in the Library already; the creator only groups it, so a failure leaves it as it is.
            setWizardMessage('Adding the collection to its creator...', 'INFO')
            try {
                if (creator.target === BEHIND_LINK) {
                    // Finding the creator asks the Site, which can take minutes: its steps stream in and show here,
                    // and joining then uses what the lookup found instead of asking the Site again.
                    const match = await lookUpCollectionCreator(created.slug, (steps) => {
                        const current = steps.find((step) => step.state === 'running' || step.state === 'waiting')
                        setWizardMessage(current
                            ? `Adding the collection to its creator: ${current.label}${current.count ? ` (${current.count})` : ''}...`
                            : 'Adding the collection to its creator...', 'INFO')
                    })
                    await setCollectionCreator(created.slug, true, match.lookupId)
                } else await addCollectionToCreator(created.slug, creator.target)
            } catch (exc) {
                toast.error(`The collection was added, but not to the creator: ${exc instanceof Error ? exc.message : String(exc)}`)
            }
        }
        // Refreshed only now that the collection has its creator: the collection's page starts from the cached
        // Library list, so a list fetched before the creator joined would show the collection without it. The
        // page opens straight away; what is not on screen refreshes behind it.
        for (const queryKey of [['localMediaProfiles'], ['downloadProfiles'], ['streamProfilesView'], ['collections'],
            ['collectionsView'], ['collection', created.slug], ['seasons'], ['creators'], ['creator']]) {
            void qc.invalidateQueries({queryKey})
        }
        clearWizardState()
        const path = `/collection/${encodeURIComponent(created.slug)}`
        // The scan of existing files waits for the episodes; its review opens on the collection's page.
        onCreated(downloadProfile && existingFiles.enabled ? `${path}?existingFiles=open` : path)
    }

    async function handleActionContinue() {
        if (!collectionAction) return
        if (collectionAction === 'index') {
            await handleFinish('index')
            return
        }
        if (collectionAction === 'stream' || collectionAction === 'download-stream') {
            // Streaming alone streams from every Site that can; beside a Download Profile, it serves the downloads.
            setStreamProfileInput((current) => ({...defaultStreamProfile(), ...current, sites: []}))
        }
        setStep(3)
    }

    // The newest episodes serve as examples in the later steps; they load in the background.
    const examples = useCollectionExamplesQuery(collectionSubmit, seasonsSubmit)

    const totalSteps = collectionAction === 'download-stream' ? 5 : collectionAction === 'download' ? 4 : collectionAction === 'stream' ? 3 : 2
    const stepTitle = step === 1 ? 'Set up collection'
        : step === 2 ? 'Choose what VODLoft should do'
        : collectionAction === 'stream' ? 'Stream Profile'
        : step === 3 ? 'Media Profile'
        : step === 4 ? 'Download Profile'
        : 'Stream Profile'

    return (
        <CollectionExamplesContext.Provider value={examples}>
        <div>
            {globalMessage && (
                <div
                    className={globalMessage.type === 'ERROR' ? 'form-error-card' : 'form-info-card'}
                    role="alert"
                    aria-live="polite"
                    style={{marginBottom: 12}}
                >
                    {globalMessage.text}
                </div>
            )}

            <div className="help" aria-live="polite" style={{marginBottom: 12}}>
                Step {step} of {totalSteps}: {stepTitle}
            </div>

            {step === 1 && (
                <ChooseCollectionStep
                    value={collectionInput}
                    onChange={setCollectionInput}
                    onSubmit={(value) => {
                        if (collectionSubmit?.type && collectionSubmit.type !== value.type) {
                            setLocalMediaProfileInput(getZodDefaults(LocalMediaProfileCreateUnionSchema))
                            setLocalMediaProfileSubmit(undefined)
                        }
                        // The download options follow how the show identifies its episodes, and its Source's episode tags.
                        if (collectionSubmit?.episodeIdentifier !== value.episodeIdentifier || collectionTagsKey(collectionSubmit) !== collectionTagsKey(value)) {
                            const tags = qc.getQueryData<EpisodeTagRead[]>(['episodeTags', value.sourceKey ?? '', value.sharingUrl ?? null, null])
                            setDownloadProfileInput(defaultDownloadProfile(value.episodeIdentifier, tags))
                            // The starting filters follow once the show's seasons are known too.
                            tagDefaultsAppliedFor.current = undefined
                            setDownloadProfileSubmit(undefined)
                            downloadProfileSubmitRef.current = undefined
                        }
                        setCollectionSubmit(value)
                    }}
                    onSeasonsSubmit={setSeasonsSubmit}
                    onContinue={() => setStep(2)}
                    onCancel={handleCancel}
                    creator={creator}
                    onCreatorChange={setCreator}
                />
            )}

            {step === 2 && (
                <CollectionActionStep
                    value={collectionAction}
                    canStreamFromSource={!collectionSite || collectionSite.streamMethods.length > 0}
                    loading={!!collectionSubmit && collectionSitePending}
                    onChange={setCollectionAction}
                    onBack={() => setStep(1)}
                    onContinue={handleActionContinue}
                    onCancel={handleCancel}
                    isSubmitting={isFinishing}
                />
            )}

            {step === 3 && collectionAction === 'stream' && (
                <StreamProfileStep
                    value={streamProfileInput}
                    onChange={setStreamProfileInput}
                    onSubmit={(value) => {
                        setStreamProfileSubmit(value)
                        streamProfileSubmitRef.current = value
                    }}
                    onBack={() => setStep(2)}
                    onFinish={() => handleFinish('stream')}
                    onCancel={handleCancel}
                    finishing={isFinishing}
                    collectionSlug={collectionSubmit?.slug}
                    collection={collectionSubmit}
                    collectionTitle={collectionSubmit?.title}
                    downloadProfileDefaults={[]}
                    action="stream"
                    episodeTypesManuallyChanged={streamEpisodeTypesManuallyChanged}
                    onEpisodeTypesManuallyChanged={() => setStreamEpisodeTypesManuallyChanged(true)}
                />
            )}

            {step === 3 && collectionSubmit && (collectionAction === 'download' || collectionAction === 'download-stream') && (
                <LocalMediaProfileStep
                    creatorId={chosenCreatorId}
                    value={localMediaProfileInput}
                    onChange={setLocalMediaProfileInput}
                    onSubmit={(value) => {
                        setLocalMediaProfileSubmit(value)
                        const settings = chosenProfileSettings(value, localMediaProfiles)
                        // The collection root fills the folder in once the example is shown; this covers a profile without one.
                        setExistingFiles((current) => current.folder ? current : {
                            ...current,
                            folder: defaultExistingFilesFolder(settings?.outputTemplate),
                        })
                        const preferredFormat = settings?.preferredFormat
                        if (collectionAction === 'download-stream' && PreferredFormatReg.is(preferredFormat)) {
                            setStreamProfileInput((current) => ({...current, preferredFormat}))
                        }
                    }}
                    onBack={() => setStep(2)}
                    onContinue={() => setStep(4)}
                    onCancel={handleCancel}
                    existingFiles={existingFiles}
                    onExistingFilesChange={setExistingFiles}
                    collectionSlug={collectionSubmit.slug}
                    collection={collectionSubmit}
                    siteKey={collectionSite?.siteKey}
                    collectionType={collectionSubmit.type}
                />
            )}

            {step === 4 && (collectionAction === 'download' || collectionAction === 'download-stream') && (
                <DownloadProfileStep
                    value={downloadProfileInput}
                    onChange={setDownloadProfileInput}
                    onSubmit={(value) => {
                        setDownloadProfileSubmit(value)
                        downloadProfileSubmitRef.current = value
                    }}
                    onBack={() => setStep(3)}
                    onContinue={() => {
                        if (collectionAction === 'download') {
                            void handleFinish('download')
                            return
                        }
                        setStep(5)
                    }}
                    onCancel={handleCancel}
                    collection={collectionSubmit}
                    seasons={seasonsSubmit ?? []}
                    continueLabel={collectionAction === 'download' ? 'Save collection' : 'Continue'}
                    finishing={isFinishing}
                />
            )}

            {step === 5 && collectionAction === 'download-stream' && (
                <StreamProfileStep
                    value={streamProfileInput}
                    onChange={setStreamProfileInput}
                    onSubmit={(value) => {
                        setStreamProfileSubmit(value)
                        streamProfileSubmitRef.current = value
                    }}
                    onBack={() => setStep(4)}
                    onFinish={() => handleFinish('download-stream')}
                    onCancel={handleCancel}
                    finishing={isFinishing}
                    collectionSlug={collectionSubmit?.slug}
                    collection={collectionSubmit}
                    collectionTitle={collectionSubmit?.title}
                    downloadProfileDefaults={wizardDownloadProfileDefaults}
                    action="download-stream"
                    episodeTypesManuallyChanged={streamEpisodeTypesManuallyChanged}
                    onEpisodeTypesManuallyChanged={() => setStreamEpisodeTypesManuallyChanged(true)}
                />
            )}
            {showRestored && (
                <UnsavedChangesBar
                    title="Unsaved collection restored"
                    message="The wizard was restored to where you left off in this browser. The collection has not been added yet."
                >
                    <button className="btn" type="button" disabled={isFinishing} onClick={onStartOver}>
                        Start over
                    </button>
                    <button className="btn btn-primary" type="button" onClick={() => setShowRestored(false)}>
                        Dismiss
                    </button>
                </UnsavedChangesBar>
            )}
        </div>
        </CollectionExamplesContext.Provider>
    )
}
