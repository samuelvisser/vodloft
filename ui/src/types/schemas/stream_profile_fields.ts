import {z} from 'zod'
import {ApiDateTimeSchema} from './datetime'
import {StreamSiteSettingsReadSchema} from './stream_profile_site'
import {EpisodeFilterSchema} from './download_profile'
import {createSelectRegistry} from '../../utils/selectRegistry'

/** Which episodes a stream profile covers. */
export const StreamProfileScopeReg = createSelectRegistry('StreamProfileScope', {
    collection: {label: 'One collection'},
    collections: {label: 'Chosen collections'},
    all: {label: 'Every collection'},
    site: {label: 'Everything from a Site'},
})
export type StreamProfileScope = (typeof StreamProfileScopeReg)['values'][number]

// ---------- What every stream profile type has ----------
// The settings that depend on a Site are in each type's `sites`, one entry per Site the profile covers.
export const StreamProfileFieldsSchema = z.object({
    title: z.string().trim().min(1),
    enableProfile: z.boolean().default(true),
    maxItems: z.int().nonnegative().default(100),
    scope: z.enum(StreamProfileScopeReg.values).default('collection'),
    /** The collection of the collection scope, or the chosen ones of the collections scope. */
    collectionIds: z.array(z.int()).default([]),
    /** The Site of the site scope. */
    siteKey: z.string().nullable().default(null),
    filters: z.array(EpisodeFilterSchema).max(50).default([]),
    /** Apps open the profile with its user name and password, not by its address alone. */
    requireSignIn: z.boolean().default(false),
    signInUsername: z.string().trim()
        .min(1, 'Enter a user name')
        .max(64, 'Keep the user name to 64 characters')
        // HTTP sign-in puts a colon between the user name and the password.
        .refine((value) => !value.includes(':'), 'A user name cannot hold a colon')
        .default('vodloft'),
})

/** Each scope has what it needs, and only a profile of one collection filters on its seasons. Kept apart from the
 *  object schemas, which are extended and picked from. */
export function refineStreamScope(
    value: {scope: StreamProfileScope; collectionIds: number[]; siteKey: string | null; filters: {field: string}[]},
    ctx: z.RefinementCtx,
) {
    if (value.scope === 'collection' && value.collectionIds.length !== 1) {
        ctx.addIssue({code: 'custom', path: ['collectionIds'], message: 'Choose the collection'})
    }
    if (value.scope === 'collections' && !value.collectionIds.length) {
        ctx.addIssue({code: 'custom', path: ['collectionIds'], message: 'Choose at least one collection'})
    }
    if (value.scope === 'site' && !value.siteKey) {
        ctx.addIssue({code: 'custom', path: ['siteKey'], message: 'Choose the Site'})
    }
    if (value.scope !== 'collection' && value.filters.some((filter) => filter.field === 'seasons')) {
        ctx.addIssue({code: 'custom', path: ['filters'], message: 'Only a profile of one collection can filter on its seasons'})
    }
    if (value.filters.filter((filter) => filter.field === 'published').length > 1) {
        ctx.addIssue({code: 'custom', path: ['filters'], message: 'Use one published line at most'})
    }
}

export const StreamProfileFieldsReadSchema = z.looseObject({
    id: z.int(),
    scope: z.enum(StreamProfileScopeReg.values),
    collectionId: z.int().nullable(),
    collectionIds: z.array(z.int()),
    siteKey: z.string().nullable(),
    enableProfile: z.boolean(),
    sites: z.array(StreamSiteSettingsReadSchema),
    filters: z.array(EpisodeFilterSchema),
    maxItems: z.number(),
    requireSignIn: z.boolean(),
    signInUsername: z.string(),
    signInPassword: z.string(),
    effectiveTitle: z.string(),
    createdAt: ApiDateTimeSchema,
    updatedAt: ApiDateTimeSchema,
})
