import {z} from 'zod'
import {ApiDateTimeSchema} from './datetime'
import {StreamSiteSettingsReadSchema} from './stream_profile_site'

// ---------- What every stream profile type has ----------
// The settings that depend on a Site are in each type's `sites`, one entry per Site of the collection.
export const StreamProfileFieldsSchema = z.object({
    title: z.string().trim().min(1),
    enableProfile: z.boolean().default(true),
    maxItems: z.int().nonnegative().default(100),
})

export const StreamProfileFieldsReadSchema = z.looseObject({
    id: z.int(),
    collectionId: z.int(),
    enableProfile: z.boolean(),
    sites: z.array(StreamSiteSettingsReadSchema),
    maxItems: z.number(),
    effectiveTitle: z.string(),
    createdAt: ApiDateTimeSchema,
    updatedAt: ApiDateTimeSchema,
})
