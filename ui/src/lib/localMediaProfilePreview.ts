import {
    LocalMediaProfilePreviewPlanSchema,
    LocalMediaProfilePreviewSchema,
    type LocalMediaProfilePreview,
} from '../types/schemas/local_media_profile_preview'
import {apiUrl} from './api'
import {postDraft, usePreview} from './usePreview'

type PreviewRequest = {
    type: 'collection' | 'video'
    outputTemplate: string
    preferredFormat: string
    filenameRestrictionMode: string
    sourceId: string
    values: Record<string, string>
    localMediaProfileId: number | null
    indexingValues: {key: string, keepNumbers?: boolean}[] | null
    episodeTitleTemplate?: string | null
    episodeDescriptionTemplate?: string | null
}

export type LocalMediaProfilePreviewState = {
    result: LocalMediaProfilePreview | null
    loading: boolean
    simulatingCustomIndexes: boolean
    error: string
}

/** The preview of an unsaved Local Media Profile, for the example the form shows. A template that uses a custom
 * index asks first whether the preview has to work through the collection's history, so the form can say so while that
 * longer preview runs. */
export function useLocalMediaProfilePreview(request: PreviewRequest | null): LocalMediaProfilePreviewState {
    const draft = request ? JSON.stringify(request) : null
    const preview = usePreview({
        key: ['localMediaProfilePreview'],
        draft,
        request: postDraft(`${apiUrl()}/local-media-profiles/preview`),
        schema: LocalMediaProfilePreviewSchema,
        failure: 'The profile could not be previewed.',
        unreachable: 'The preview is temporarily unavailable.',
        // Once a preview has settled, it stays while the next one loads.
        keepPrevious: true,
    })
    const plan = usePreview({
        key: ['localMediaProfilePreviewPlan'],
        draft,
        request: postDraft(`${apiUrl()}/local-media-profiles/preview/plan`),
        schema: LocalMediaProfilePreviewPlanSchema,
        failure: 'The preview could not be planned.',
        enabled: request?.type === 'collection' && request.outputTemplate.includes('custom_index'),
    })
    const loading = draft !== null && !preview.current
    return {
        result: draft !== null && !preview.isError ? preview.data ?? null : null,
        error: draft !== null && preview.isError && !preview.isFetching ? preview.error.message : '',
        loading,
        simulatingCustomIndexes: loading && plan.current && !!plan.data?.simulatesCustomIndexes,
    }
}
