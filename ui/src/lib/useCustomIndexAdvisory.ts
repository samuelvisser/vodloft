import {CustomIndexAdvisoryResultSchema} from '../types/schemas/output_template_advisory'
import {apiUrl} from './api'
import {postDraft, usePreview} from './usePreview'

/** Independent of preview requests: advice must never delay rendering or saving. */
export function useCustomIndexAdvisory(request: string | null) {
    const advisory = usePreview({
        key: ['customIndexAdvisory'],
        draft: request,
        request: postDraft(`${apiUrl()}/local-media-profiles/advisory/custom-index`),
        schema: CustomIndexAdvisoryResultSchema,
        failure: 'Advisory request failed',
    })
    // Hide outdated diagnostics as soon as the template/definitions change.
    // In particular, a stale suggestion must never overwrite newer typing.
    return {
        advisories: advisory.current ? advisory.data?.advisories ?? [] : [],
        unavailable: request !== null && advisory.isError && !advisory.isFetching,
    }
}
