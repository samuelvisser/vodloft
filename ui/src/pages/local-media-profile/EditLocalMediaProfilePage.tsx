import {type FormEvent, useCallback, useEffect, useRef, useState} from 'react'
import {useNavigate, useParams, useSearchParams} from 'react-router-dom'
import LocalMediaProfileForm, {profileMode} from '../../components/LocalMediaProfile/LocalMediaProfileForm'
import IndexingValuesEditorButton from '../../components/LocalMediaProfile/IndexingValuesEditorButton'
import ConfirmDialog from '../../components/ConfirmDialog/ConfirmDialog'
import FileRenamePreview from '../../components/common/ChangePreview/FileRenamePreview'
import {useQuery, useQueryClient} from '@tanstack/react-query'
import {useForm, UseFormReturn} from 'react-hook-form'
import {zodResolver} from '@hookform/resolvers/zod'
import {
    LocalMediaProfileRead,
    LocalMediaProfileUpdateIn,
    LocalMediaProfileUpdateOut,
} from '../../types/schemas/local_media_profile'
import {
    CollectionLocalMediaProfileUpdateIn,
    CollectionLocalMediaProfileUpdateSchema,
} from '../../types/schemas/collection_local_media_profile'
import {
    VideoLocalMediaProfileUpdateIn,
    VideoLocalMediaProfileUpdateSchema,
} from '../../types/schemas/video_local_media_profile'
import {WithRoot} from '../../types/form'
import {buildLocalMediaProfileOnSubmit} from '../../components/LocalMediaProfile/LocalMediaProfileForm'
import {effectiveFilenameMode, LocalMediaProfileTypeReg, localMediaProfileEndpoint} from '../../types/local_media_profile'
import {useLibraryDefaults} from '../../lib/settings'
import {
    clearLocalMediaProfileDraft,
    editLocalMediaProfileDraftKey,
    loadLocalMediaProfileDraft,
    saveLocalMediaProfileDraft,
} from '../../components/LocalMediaProfile/localMediaProfileDraft'
import {RequestedFieldsProvider, requestedOrigin} from '../../components/common/RequestedField'
import {ProfileFitProvider} from '../../components/LocalMediaProfile/ProfileFit'
import UnsavedChangesBar from '../../components/FormDraft/UnsavedChangesBar'
import {apiUrl} from '../../lib/api'
import Breadcrumb from '../../components/common/Breadcrumb/Breadcrumb'
import {useDocumentTitle} from '../../lib/useDocumentTitle'

function canonicalProfileValues(profile: LocalMediaProfileRead): LocalMediaProfileUpdateIn {
    if (profile.type === 'video') return VideoLocalMediaProfileUpdateSchema.parse(profile)
    return CollectionLocalMediaProfileUpdateSchema.parse(profile)
}

export default function EditLocalMediaProfilePage() {
    const navigate = useNavigate()
    const {slug} = useParams<{ slug: string }>()
    // A link can ask for what the profile is available for and a Site, as one to add a profile does.
    const [searchParams] = useSearchParams()
    const qc = useQueryClient()
    const systemFilenameMode = useLibraryDefaults().data?.filenameRestrictionMode
    const initializedSlug = useRef<string | undefined>(undefined)
    const renameDecisionRef = useRef<boolean | null>(null)
    const [draftReady, setDraftReady] = useState(false)
    const [restoredDraft, setRestoredDraft] = useState(false)
    const [renameTemplateConfirm, setRenameTemplateConfirm] = useState(false)

    // The cache can still hold the profile as it was before the last save, so the form waits for this visit's own
    // load instead of starting from it.
    const {data: profile, isFetchedAfterMount, error} = useQuery<LocalMediaProfileRead | undefined>({
        queryKey: ['localMediaProfile', slug],
        enabled: !!slug,
        refetchOnMount: 'always',
        queryFn: async ({signal}) => {
            const res = await fetch(`${apiUrl()}/local-media-profiles/${slug}`, {signal, credentials: 'include'})
            if (!res.ok) throw new Error(`Failed to load profile (${res.status})`)
            return await res.json() as Promise<LocalMediaProfileRead>
        },
    })
    useDocumentTitle(profile ? `Edit ${profile.name}` : 'Edit local media profile')

    const formCollection = useForm<WithRoot<CollectionLocalMediaProfileUpdateIn>>({
        resolver: zodResolver(CollectionLocalMediaProfileUpdateSchema),
        mode: 'onBlur',
        shouldFocusError: true,
    })

    const formVideo = useForm<WithRoot<VideoLocalMediaProfileUpdateIn>>({
        resolver: zodResolver(VideoLocalMediaProfileUpdateSchema),
        mode: 'onBlur',
        shouldFocusError: true,
    })

    const form = (
        profile?.type === 'video' ? formVideo : formCollection
    ) as UseFormReturn<any>

    useEffect(() => {
        if (!isFetchedAfterMount || !profile || !slug || initializedSlug.current === slug) return

        const canonical = canonicalProfileValues(profile)
        const draftKey = editLocalMediaProfileDraftKey(slug)
        const draft = loadLocalMediaProfileDraft<LocalMediaProfileUpdateIn>(draftKey)
        const restoredValues = draft?.mode === profile.type
            ? {
                ...canonical,
                ...draft.values,
                type: canonical.type,
                id: canonical.id,
                slug: canonical.slug,
            }
            : canonical
        const hasRestoredChanges = (
            draft?.mode === profile.type
            && JSON.stringify(restoredValues) !== JSON.stringify(canonical)
        )

        form.reset(restoredValues)
        initializedSlug.current = slug
        setRestoredDraft(hasRestoredChanges)
        if (draft && !hasRestoredChanges) clearLocalMediaProfileDraft(draftKey)
        setDraftReady(true)
    }, [isFetchedAfterMount, profile, slug, form])

    useEffect(() => {
        if (!draftReady || !profile || !slug) return
        const draftKey = editLocalMediaProfileDraftKey(slug)
        const subscription = form.watch((values) => {
            saveLocalMediaProfileDraft<LocalMediaProfileUpdateIn>(draftKey, {
                mode: profile.type,
                values: values as Partial<LocalMediaProfileUpdateIn>,
            })
        })
        return () => subscription.unsubscribe()
    }, [draftReady, form, profile, slug])

    const onCancel = useCallback(() => {
        if (slug) clearLocalMediaProfileDraft(editLocalMediaProfileDraftKey(slug))
        navigate('/local-media-profiles')
    }, [navigate, slug])

    if (slug && !isFetchedAfterMount) {
        return (
            <section className="view" aria-labelledby="edit-media-profile-title">
                <div className="view-header">
                    <h1 id="edit-media-profile-title">Edit media profile</h1>
                </div>
                <p>Loading…</p>
            </section>
        )
    }

    if (!slug || !profile || error) {
        return (
            <section className="view" aria-labelledby="edit-media-profile-title">
                <div className="view-header">
                    <h1 id="edit-media-profile-title">Edit media profile</h1>
                </div>
                <p>Profile not found.</p>
                <div className="actions" style={{marginTop: 12}}>
                    <button type="button" className="btn" onClick={onCancel}>Back</button>
                </div>
            </section>
        )
    }

    const submitFn = async (data: LocalMediaProfileUpdateOut) => {
        try {
            const endpoint = localMediaProfileEndpoint(profile.type)
            const renameQuery = renameDecisionRef.current ? '?rename_files=true' : ''
            const response = await fetch(`${apiUrl()}/${endpoint}/${data.slug}${renameQuery}`, {
                method: 'PATCH',
                headers: {'Content-Type': 'application/json'},
                credentials: 'include',
                body: JSON.stringify(data),
            })
            if (!response.ok) renameDecisionRef.current = null
            return response
        } catch (submitError) {
            renameDecisionRef.current = null
            throw submitError
        }
    }

    const onSuccess = async () => {
        renameDecisionRef.current = null
        setRestoredDraft(false)
        clearLocalMediaProfileDraft(editLocalMediaProfileDraftKey(slug))
        // A new name gives the profile a new slug, so loading the page's own profile again would find nothing at
        // the old one and wait for a retry. The page closes anyway: only mark it stale.
        void qc.invalidateQueries({queryKey: ['localMediaProfile', slug], refetchType: 'none'})
        void qc.invalidateQueries({queryKey: ['localMediaProfiles']})
        navigate('/local-media-profiles')
    }

    const onUpdate = buildLocalMediaProfileOnSubmit(form, submitFn, {
        onSuccess,
        mode: 'update',
    })

    const onFormSubmit = (event: FormEvent<HTMLFormElement>) => {
        // A new filename mode names the files differently, just like a new template.
        const outputTemplateChanged = (
            profile.type === 'collection' && (
                form.getValues('outputTemplate') !== profile.outputTemplate
                || effectiveFilenameMode(form.getValues('filenameRestrictionMode'), systemFilenameMode)
                    !== effectiveFilenameMode(profile.filenameRestrictionMode, systemFilenameMode)
            )
        )
        const indexKeysChanged = profile.type === 'collection' &&
            JSON.stringify((form.getValues('indexingValues') ?? []).map((value: {key: string, keepNumbers?: boolean}) => `${value.key}:${!!value.keepNumbers}`).sort()) !==
            JSON.stringify(profile.indexingValues.map(({key, keepNumbers}) => `${key}:${!!keepNumbers}`).sort())
        if ((outputTemplateChanged || indexKeysChanged) && renameDecisionRef.current === null) {
            void form.handleSubmit(() => setRenameTemplateConfirm(true))(event)
            return
        }
        void onUpdate(event)
    }

    const continueTemplateSave = (renameFiles: boolean) => {
        renameDecisionRef.current = renameFiles
        setRenameTemplateConfirm(false)
        void onUpdate()
    }

    const discardRestoredDraft = () => {
        const canonical = canonicalProfileValues(profile)
        form.reset(canonical)
        clearLocalMediaProfileDraft(editLocalMediaProfileDraftKey(slug))
        renameDecisionRef.current = null
        setRestoredDraft(false)
    }

    const formId = 'edit-local-media-profile-form'
    const {formState: {isSubmitting}} = form

    return (
        <section className="view" aria-labelledby="edit-media-profile-title">
            <Breadcrumb className="page-breadcrumb" items={[
                {label: 'Local Media Profiles', to: '/local-media-profiles'},
                {label: profile.name, to: `/local-media-profile/${profile.slug}`},
            ]}/>
            <div className="view-header">
                <h1 id="edit-media-profile-title">Edit local media profile</h1>
                {profile.type === 'collection' && <IndexingValuesEditorButton form={form} className="btn" label="Indexing values"/>}
            </div>

            <form id={formId} className="form local-media-profile-form" onSubmit={onFormSubmit} noValidate>
                <div className="form-row">
                    <label>Profile type</label>
                    <div style={{padding: '6px 0'}}>{LocalMediaProfileTypeReg.getLabelLoose(profile.type)}</div>
                </div>

                <RequestedFieldsProvider mode="edit" ready={draftReady} origin={requestedOrigin(searchParams)}>
                    <ProfileFitProvider value={{type: profile.type, scope: searchParams.get('for'), site: searchParams.get('site')}}>
                        <LocalMediaProfileForm form={form} mode={profileMode(profile.type)} isCreating={false}/>
                    </ProfileFitProvider>
                </RequestedFieldsProvider>

                <div className="actions">
                    <button type="button" className="btn" onClick={onCancel}>Cancel</button>
                    <input type="submit" className="btn btn-primary" value="Save changes" disabled={isSubmitting}/>
                </div>
            </form>

            {restoredDraft ? (
                <UnsavedChangesBar
                    title="Unsaved changes restored"
                    message="This form was restored from changes saved in this browser. They have not been saved to VODLoft yet."
                >
                    <button className="btn" type="button" disabled={isSubmitting} onClick={discardRestoredDraft}>
                        Discard
                    </button>
                    <button className="btn btn-primary" type="submit" form={formId} disabled={isSubmitting}>
                        {isSubmitting ? 'Saving…' : 'Save changes'}
                    </button>
                </UnsavedChangesBar>
            ) : null}

            <ConfirmDialog
                open={renameTemplateConfirm}
                title="Rename existing files?"
                onDismiss={() => {
                    if (!isSubmitting) setRenameTemplateConfirm(false)
                }}
                dismissOnOverlayClick={!isSubmitting}
                cancelButton={{
                    label: 'Save without renaming',
                    disabled: isSubmitting,
                    onClick: () => continueTemplateSave(false),
                }}
                confirmButton={{
                    label: isSubmitting ? 'Saving…' : 'Save and rename files',
                    disabled: isSubmitting,
                    onClick: () => continueTemplateSave(true),
                }}
            >
                <p>
                    The output path rules changed. VODLoft will reconcile Episode indexes before renaming existing files that use this Local Media Profile.
                </p>
                <FileRenamePreview
                    profileSlug={profile.slug}
                    draft={renameTemplateConfirm ? {
                        outputTemplate: form.getValues('outputTemplate'),
                        filenameRestrictionMode: form.getValues('filenameRestrictionMode'),
                    } : null}
                />
                <p>
                    Close this dialog to keep editing, or save without moving existing files and run File Rename later from a collection's Actions menu.
                </p>
            </ConfirmDialog>
        </section>
    )
}
