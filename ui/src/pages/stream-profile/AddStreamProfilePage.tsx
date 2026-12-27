import {useCallback, useEffect, useMemo, useRef, useState} from 'react'
import {useForm} from 'react-hook-form'
import {zodResolver} from '@hookform/resolvers/zod'
import {useNavigate, useSearchParams} from 'react-router-dom'
import {useCollectionDownloadProfilesView, useCollections} from '../../lib/queries'
import {getZodDefaults} from '../../utils/defaultZod'
import {buildServerAwareSubmit} from '../../utils/buildServerAwareSubmit'
import StreamProfileForm from '../../components/StreamProfile/StreamProfileForm'
import SegmentedOptions from '../../components/SegmentedOptions/SegmentedOptions'
import {STREAM_PROFILE_TYPES, type StreamProfileType} from '../../components/StreamProfile/streamProfileTypes'
import {useQueryClient} from '@tanstack/react-query'
import ReadMore from "../../utils/ReadMore";
import {downloadedEpisodeTypes} from '../../components/DownloadProfile/episodeFilters'
import {apiUrl} from '../../lib/api'
import UnsavedChangesBar from '../../components/FormDraft/UnsavedChangesBar'
import {
    addStreamProfileDraftKey,
    clearStreamProfileDraft,
    loadStreamProfileDraft,
    saveStreamProfileDraft,
} from '../../components/StreamProfile/streamProfileDraft'
import {useDocumentTitle} from '../../lib/useDocumentTitle'

// Settings whose defaults differ per type, so they start from the new type's default when the type changes: each
// Site's settings start again from what the Site offers that type, and a share signs in where a feed does not.
const OWN_FIELDS = {sites: true, requireSignIn: true}

export default function AddStreamProfilePage() {
    useDocumentTitle('Add Stream Profile')
    // Discarding a restored draft mounts a fresh form, so every field starts from its default again.
    const [generation, setGeneration] = useState(0)
    return (
        <AddStreamProfileForm
            key={generation}
            onDiscardDraft={() => {
                clearStreamProfileDraft(addStreamProfileDraftKey())
                setGeneration((current) => current + 1)
            }}
        />
    )
}

function AddStreamProfileForm({onDiscardDraft}: {onDiscardDraft: () => void}) {
    const navigate = useNavigate()
    const [searchParams] = useSearchParams()
    const qc = useQueryClient()
    // What was typed here before, such as before leaving to create the Download Profile this profile needs.
    const draftKey = addStreamProfileDraftKey()
    const restoredDraft = useMemo(() => loadStreamProfileDraft(draftKey), [draftKey])

    const [mode, setMode] = useState<StreamProfileType>(restoredDraft?.mode ?? 'rss')
    const createSchema = STREAM_PROFILE_TYPES[mode].createSchema

    const {data: collections} = useCollections()

    const form = useForm<any>({
        resolver: (values, context, options) => zodResolver(createSchema as any)(values, context, options),
        mode: 'onBlur',
        shouldFocusError: true,
        defaultValues: {...getZodDefaults(STREAM_PROFILE_TYPES[mode].createSchema), ...restoredDraft?.values},
    })

    useEffect(() => {
        const subscription = form.watch((values) => saveStreamProfileDraft(draftKey, {mode, values}))
        return () => subscription.unsubscribe()
    }, [draftKey, form, mode])

    // Another type keeps what both types have, and starts its own settings from their defaults. What it covers starts
    // from the type's default too (every collection for a playlist or share), until the user chose it.
    const changeMode = (next: StreamProfileType) => {
        if (next === mode) return
        const current = form.getValues()
        const schema = STREAM_PROFILE_TYPES[next].createSchema
        const scopeChosen = form.getFieldState('scope').isDirty || prefillApplied.current && !!requestedCollectionSlug
        const own = scopeChosen ? OWN_FIELDS : {...OWN_FIELDS, scope: true, collectionIds: true, siteKey: true}
        const shared = Object.keys(schema.shape).filter((key) => key in current && !(key in own))
        form.reset({...getZodDefaults(schema), ...Object.fromEntries(shared.map((key) => [key, current[key]]))})
        setMode(next)
        saveStreamProfileDraft(draftKey, {mode: next, values: form.getValues()})
    }
    const {watch, formState: {errors, isSubmitting}} = form
    const prefillApplied = useRef(false)
    const requestedCollectionSlug = searchParams.get('collection')
    // Download Profiles suggest the episode types of a profile of one collection.
    const collectionIds = (watch('collectionIds') ?? []) as number[]
    const selectedCollectionId = watch('scope') === 'collection' ? collectionIds[0] : undefined
    const useDownloads = ((watch('sites') ?? []) as {useDownloads: boolean}[]).some((site) => site.useDownloads)
    const selectedCollection = collections?.find((collection) => collection.id === selectedCollectionId)
    const {data: downloadProfiles} = useCollectionDownloadProfilesView(selectedCollection?.slug)

    const downloadProfileDefaults = useMemo(() => {
        if (!selectedCollection) return []
        if (!downloadProfiles) return undefined
        return downloadProfiles
            .map((profile) => ({
                id: profile.id,
                preferredFormat: profile.localMediaProfilePreferredFormat,
                episodeTypes: downloadedEpisodeTypes(profile.filters),
                enabled: profile.enableProfile,
            }))
    }, [downloadProfiles, selectedCollection?.slug])

    useEffect(() => {
        if (prefillApplied.current || !requestedCollectionSlug || !Array.isArray(collections)) return
        // A restored draft already covers what the user chose.
        if (restoredDraft?.values.scope != null) {
            prefillApplied.current = true
            return
        }
        const requestedCollection = collections.find((collection) => collection.slug === requestedCollectionSlug)
        if (!requestedCollection) return

        form.setValue('scope', 'collection', {shouldDirty: false})
        form.setValue('collectionIds', [requestedCollection.id], {shouldDirty: false, shouldValidate: true})
        prefillApplied.current = true
    }, [form, requestedCollectionSlug, collections])

    const onCancel = useCallback(() => {
        clearStreamProfileDraft(draftKey)
        navigate('/stream-profiles')
    }, [draftKey, navigate])

    const submitFn = async (data: unknown) => {
        return fetch(`${apiUrl()}/${STREAM_PROFILE_TYPES[mode].endpoint}`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            credentials: 'include',
            body: JSON.stringify(data),
        })
    }

    const onSuccess = async (result: {id: number}) => {
        await qc.invalidateQueries({queryKey: ['streamProfilesView']})
        clearStreamProfileDraft(draftKey)
        navigate(`/edit-stream-profile/${mode}/${result.id}`)
    }

    const onSubmit = buildServerAwareSubmit(form as any, submitFn, {
        onSuccess,
        successStatuses: [201],
    })
    const waitingForDownloadProfileDefaults = !!selectedCollectionId && useDownloads && downloadProfiles === undefined

    return (
        <section className="view" aria-labelledby="add-stream-profile-title">
            <div className="view-header">
                <h1 id="add-stream-profile-title">Add Stream Profile</h1>
            </div>

            <form id="add-stream-profile-form" className="form" onSubmit={onSubmit} noValidate>
                {errors.root && (
                    <div className="form-error-card" role="alert" aria-live="polite">
                        {String(errors.root.message)}
                    </div>
                )}

                <div className="form-row">
                    <label>Profile type</label>
                    <SegmentedOptions
                        name="stream-profile-mode"
                        value={mode}
                        onChange={(v) => changeMode(v as StreamProfileType)}
                        options={[
                            {
                                value: 'rss',
                                label: 'RSS',
                                description: (
                                    <ReadMore summary={<span>A podcast feed of your collections.</span>}>
                                        <p>RSS is the technology used to distribute podcast feeds.</p>
                                        <p>With an RSS Stream Profile in VODLoft, you can effectively create your very own podcast from
                                        the collections in your library. This is great when you want to listen to the versions included with
                                        your membership using your favorite podcast app.</p>
                                    </ReadMore>
                                ),
                            },
                            {
                                value: 'iptv',
                                label: 'IPTV',
                                description: (
                                    <ReadMore summary={<span>TV channels with a programme guide.</span>}>
                                        <p>
                                            With an IPTV Stream Profile, each collection becomes a channel in TV apps such as
                                            TiviMate, Kodi&apos;s IPTV Simple, or Jellyfin and Emby Live TV. Live episodes play
                                            live on the channel, and TV apps with catch-up play older episodes from the guide.
                                        </p>
                                    </ReadMore>
                                ),
                            },
                            {
                                value: 'webdav',
                                label: 'WebDAV',
                                description: (
                                    <ReadMore summary={<span>A network folder laid out as TV shows.</span>}>
                                        <p>
                                            With a WebDAV Stream Profile, your collections become a read-only network folder
                                            with a show folder each, which media players such as Infuse, Kodi and VLC show as
                                            TV shows, with their artwork and episode details. It lists the episodes VODLoft has
                                            a whole file of.
                                        </p>
                                    </ReadMore>
                                ),
                            },
                        ]}
                    />
                </div>

                <StreamProfileForm
                    form={form as any}
                    mode={mode}
                    collectionRoot={false}
                    isCreating
                    downloadProfileDefaults={downloadProfileDefaults}
                />

                <div className="actions">
                    <button type="button" className="btn" onClick={onCancel}>Cancel</button>
                    <input
                        type="submit"
                        className="btn btn-primary"
                        value="Create profile"
                        disabled={isSubmitting || waitingForDownloadProfileDefaults}
                    />
                </div>
            </form>

            {restoredDraft ? (
                <UnsavedChangesBar
                    title="Unsaved changes restored"
                    message="This form was restored from a profile you started in this browser. It has not been created in VODLoft yet."
                >
                    <button className="btn" type="button" disabled={isSubmitting} onClick={onDiscardDraft}>
                        Discard
                    </button>
                    <button className="btn btn-primary" type="submit" form="add-stream-profile-form" disabled={isSubmitting}>
                        {isSubmitting ? 'Creating…' : 'Create profile'}
                    </button>
                </UnsavedChangesBar>
            ) : null}
        </section>
    )
}
