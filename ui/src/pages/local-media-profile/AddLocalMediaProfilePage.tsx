import {useCallback, useEffect, useMemo, useState} from 'react'
import LocalMediaProfileForm, {profileMode} from '../../components/LocalMediaProfile/LocalMediaProfileForm'
import IndexingValuesEditorButton from '../../components/LocalMediaProfile/IndexingValuesEditorButton'
import {useNavigate, useSearchParams} from 'react-router-dom'
import {useQuery, useQueryClient} from '@tanstack/react-query'
import {
    LocalMediaProfileCreateIn,
    LocalMediaProfileCreateOut,
    LocalMediaProfileRead,
} from '../../types/schemas/local_media_profile'
import {
    CollectionLocalMediaProfileCreateIn,
    CollectionLocalMediaProfileCreateSchema,
} from '../../types/schemas/collection_local_media_profile'
import {
    VideoLocalMediaProfileCreateIn,
    VideoLocalMediaProfileCreateSchema,
} from '../../types/schemas/video_local_media_profile'
import {useForm, UseFormReturn} from 'react-hook-form'
import {zodResolver} from '@hookform/resolvers/zod'
import {WithRoot} from '../../types/form'
import {buildLocalMediaProfileOnSubmit} from '../../components/LocalMediaProfile/LocalMediaProfileForm'
import {OriginName, ProfileFitProvider} from '../../components/LocalMediaProfile/ProfileFit'
import RequestedField, {RequestedFieldsProvider, requestedOrigin} from '../../components/common/RequestedField'
import SegmentedOptions from '../../components/SegmentedOptions/SegmentedOptions'
import {
    addLocalMediaProfileDraftKey,
    clearLocalMediaProfileDraft,
    loadLocalMediaProfileDraft,
    saveLocalMediaProfileDraft,
} from '../../components/LocalMediaProfile/localMediaProfileDraft'
import UnsavedChangesBar from '../../components/FormDraft/UnsavedChangesBar'
import {getZodDefaults} from '../../utils/defaultZod'
import {LocalMediaProfileType, LocalMediaProfileTypeReg, PreferredFormatReg, safeReturnPath, localMediaProfileEndpoint} from '../../types/local_media_profile'
import {apiUrl} from '../../lib/api'
import {useDocumentTitle} from '../../lib/useDocumentTitle'


/** The settings of an existing profile as a new profile, under a name the user still has to accept. */
function duplicateValues(profile: LocalMediaProfileRead): LocalMediaProfileCreateIn {
    const values = {...profile, name: `${profile.name} (copy)`}
    if (profile.type === 'video') return VideoLocalMediaProfileCreateSchema.parse(values)
    return CollectionLocalMediaProfileCreateSchema.parse(values)
}

export default function AddLocalMediaProfilePage() {
    const [searchParams] = useSearchParams()
    const duplicateSlug = searchParams.get('duplicate')
    useDocumentTitle(duplicateSlug ? 'Duplicate local media profile' : 'Add local media profile')
    // Discarding a restored draft mounts a fresh form, so every field starts from its default again.
    const [generation, setGeneration] = useState(0)

    // The cache can still hold the profile as it was before its last save: copy it as loaded now.
    const {data: source, isFetchedAfterMount, error} = useQuery<LocalMediaProfileRead>({
        queryKey: ['localMediaProfile', duplicateSlug],
        enabled: !!duplicateSlug,
        refetchOnMount: 'always',
        queryFn: async ({signal}) => {
            const res = await fetch(`${apiUrl()}/local-media-profiles/${encodeURIComponent(duplicateSlug!)}`, {signal, credentials: 'include'})
            if (!res.ok) throw new Error(`Failed to load profile (${res.status})`)
            return await res.json() as LocalMediaProfileRead
        },
    })

    if (!duplicateSlug) {
        return (
            <AddLocalMediaProfileForm
                key={generation}
                onDiscardDraft={() => {
                    clearLocalMediaProfileDraft(addLocalMediaProfileDraftKey())
                    setGeneration((current) => current + 1)
                }}
            />
        )
    }

    if (!isFetchedAfterMount || !source || error) {
        return (
            <section className="view" aria-labelledby="add-media-profile-title">
                <div className="view-header">
                    <h1 id="add-media-profile-title">Duplicate local media profile</h1>
                </div>
                <p>{!isFetchedAfterMount ? 'Loading…' : 'Profile not found.'}</p>
            </section>
        )
    }

    return <AddLocalMediaProfileForm key={source.slug} source={source}/>
}

function AddLocalMediaProfileForm({source, onDiscardDraft}: { source?: LocalMediaProfileRead, onDiscardDraft?: () => void }) {
    const navigate = useNavigate()
    const [searchParams] = useSearchParams()
    const qc = useQueryClient()
    // A duplicate starts from its source profile and leaves the draft of a new profile alone.
    const draftKey = source ? null : addLocalMediaProfileDraftKey()
    const restoredDraft = useMemo(
        () => source
            ? {mode: source.type, values: duplicateValues(source)}
            : loadLocalMediaProfileDraft<LocalMediaProfileCreateIn>(addLocalMediaProfileDraftKey()),
        [source],
    )
    const requestedMode = searchParams.get('type')
    const explicitType = !source && LocalMediaProfileTypeReg.is(requestedMode) ? requestedMode : undefined
    const initialType: LocalMediaProfileType = explicitType || (restoredDraft?.mode ?? 'collection')
    const [profileType, setProfileType] = useState<LocalMediaProfileType>(initialType)
    const mode = profileMode(profileType)
    // A draft is only kept once something is typed, so a draft that is there holds the user's own changes.
    const showRestored = !source && !!restoredDraft

    const formCollection = useForm<WithRoot<CollectionLocalMediaProfileCreateIn>>({
        resolver: zodResolver(CollectionLocalMediaProfileCreateSchema),
        mode: 'onBlur',
        shouldFocusError: true,
        defaultValues: {
            ...getZodDefaults(CollectionLocalMediaProfileCreateSchema),
            ...(restoredDraft?.mode === 'collection'
                ? restoredDraft.values as Partial<CollectionLocalMediaProfileCreateIn>
                : {}),
        },
    })

    const formVideo = useForm<WithRoot<VideoLocalMediaProfileCreateIn>>({
        resolver: zodResolver(VideoLocalMediaProfileCreateSchema),
        mode: 'onBlur',
        shouldFocusError: true,
        defaultValues: {
            ...getZodDefaults(VideoLocalMediaProfileCreateSchema),
            ...(restoredDraft?.mode === 'video'
                ? restoredDraft.values as Partial<VideoLocalMediaProfileCreateIn>
                : {}),
        },
    })

    const form = ({collection: formCollection, video: formVideo}[profileType]) as UseFormReturn<any>

    // Opened to download a collection, video or movie: the link asks for the profile type, what the profile is
    // available for and the Site, and each of those fields starts as the broadest choice that fits it.
    const fitsScope = searchParams.get('for')
    const fitsSite = searchParams.get('site')
    const fitsFormat = PreferredFormatReg.normalize(searchParams.get('format'))
    // Opened from a collection's page: its examples come from that collection.
    const rawCollectionId = Number(searchParams.get('collection') ?? NaN)
    const fitsCollectionId = Number.isInteger(rawCollectionId) ? rawCollectionId : undefined
    const fit = useMemo(
        () => ({type: explicitType, scope: fitsScope, site: fitsSite, format: fitsFormat, collectionId: fitsCollectionId}),
        [explicitType, fitsScope, fitsSite, fitsFormat, fitsCollectionId],
    )

    useEffect(() => {
        if (!draftKey) return
        const saveDraft = (values: Partial<LocalMediaProfileCreateIn>) => {
            saveLocalMediaProfileDraft<LocalMediaProfileCreateIn>(draftKey, {
                mode: profileType,
                values,
            })
        }

        const subscription = form.watch((values) => {
            saveDraft(values as Partial<LocalMediaProfileCreateIn>)
        })
        return () => subscription.unsubscribe()
    }, [draftKey, form, profileType])

    const submitFn = async (data: LocalMediaProfileCreateOut) => {
        const endpoint = localMediaProfileEndpoint(profileType)
        return fetch(`${apiUrl()}/${endpoint}`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            credentials: 'include',
            body: JSON.stringify(data),
        })
    }

    // Opened from another form, such as a Download Profile that needs this profile: back there, with the new
    // profile chosen.
    const returnTo = source ? undefined : safeReturnPath(searchParams.get('returnTo'))
    const onSuccess = async (created: {id?: number} | undefined) => {
        await qc.invalidateQueries({queryKey: ['localMediaProfiles']})
        if (draftKey) clearLocalMediaProfileDraft(draftKey)
        if (returnTo && created?.id != null) {
            const [path, query = ''] = returnTo.split('?', 2)
            const params = new URLSearchParams(query)
            params.set('localMediaProfile', String(created.id))
            navigate(`${path}?${params}`)
        } else {
            navigate('/local-media-profiles')
        }
    }

    const onCancel = useCallback(() => {
        if (draftKey) clearLocalMediaProfileDraft(draftKey)
        navigate(returnTo ?? '/local-media-profiles')
    }, [draftKey, navigate, returnTo])

    const onCreate = buildLocalMediaProfileOnSubmit(form, submitFn, {
        onSuccess,
        mode: 'create',
    })

    const {formState: {isSubmitting}} = form
    const formId = 'add-local-media-profile-form'

    return (
        <section className="view" aria-labelledby="add-media-profile-title">
            <div className="view-header">
                <h1 id="add-media-profile-title">{source ? 'Duplicate local media profile' : 'Add local media profile'}</h1>
                {mode === 'collection' && <IndexingValuesEditorButton form={form} className="btn" label="Indexing values"/>}
            </div>

            <RequestedFieldsProvider mode="create" origin={requestedOrigin(searchParams)}>
            <ProfileFitProvider value={fit}>
            <form id={formId} className="form local-media-profile-form" onSubmit={onCreate} noValidate>
                <div className="form-row">
                    <label>Profile type</label>
                    {source ? (
                        <div style={{padding: '6px 0'}}>{LocalMediaProfileTypeReg.getLabelLoose(source.type)}</div>
                    ) : <RequestedField
                        id="type"
                        requested={explicitType}
                        value={profileType}
                        apply={() => setProfileType(explicitType!)}
                        fits={() => profileType === explicitType}
                        incompatible={explicitType && <>
                            A {LocalMediaProfileTypeReg.getLabel(profileType)} profile won't be offered <OriginName prefix="for"/>,
                            which needs a {LocalMediaProfileTypeReg.getLabel(explicitType)} profile.
                        </>}
                    ><SegmentedOptions
                        name="local-media-profile-mode"
                        value={profileType}
                        onChange={(value) => setProfileType(value as LocalMediaProfileType)}
                        options={[
                            {
                                value: 'collection',
                                label: 'Collection',
                                description: 'Store the episodes of podcasts and series, and the tracks or music videos of music',
                            },
                            {
                                value: 'video',
                                label: 'Video',
                                description: 'Store single videos and movies added on their own',
                            },
                        ]}
                    /></RequestedField>}
                </div>

                <LocalMediaProfileForm form={form} mode={mode} isCreating/>

                <div className="actions">
                    <button type="button" className="btn" onClick={onCancel}>Cancel</button>
                    <input type="submit" className="btn btn-primary" value="Create profile" disabled={isSubmitting}/>
                </div>
            </form>
            </ProfileFitProvider>
            </RequestedFieldsProvider>

            {showRestored ? (
                <UnsavedChangesBar
                    title="Unsaved changes restored"
                    message="This form was restored from a profile you started in this browser. It has not been created in VODLoft yet."
                >
                    <button className="btn" type="button" disabled={isSubmitting} onClick={onDiscardDraft}>
                        Discard
                    </button>
                    <button className="btn btn-primary" type="submit" form={formId} disabled={isSubmitting}>
                        {isSubmitting ? 'Creating…' : 'Create profile'}
                    </button>
                </UnsavedChangesBar>
            ) : null}
        </section>
    )
}
