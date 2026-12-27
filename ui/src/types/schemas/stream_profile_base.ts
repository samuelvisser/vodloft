import {z} from 'zod'
import {ApiDateTimeSchema} from './datetime'
import {RssStreamProfileReadSchema} from './rss_stream_profile'
import {IptvStreamProfileReadSchema} from './iptv_stream_profile'
import {WebdavStreamProfileReadSchema} from './webdav_stream_profile'
import {StreamSiteSettingsReadSchema} from './stream_profile_site'
import {StreamProfileScopeReg} from './stream_profile_fields'

export const StreamProfileReadSchema = z.looseObject({
    id: z.int(),
    scope: z.enum(StreamProfileScopeReg.values),
    collectionId: z.int().nullable(),
    siteKey: z.string().nullable(),
    effectiveTitle: z.string(),
    enableProfile: z.boolean(),
    sites: z.array(StreamSiteSettingsReadSchema),
    type: z.enum(['rss', 'iptv', 'webdav']),
    createdAt: ApiDateTimeSchema,
    updatedAt: ApiDateTimeSchema,
})
export type StreamProfileRead = z.infer<typeof StreamProfileReadSchema>

// Unified read view from /stream-profiles/as-view
export const StreamProfileReadViewSchema = StreamProfileReadSchema.extend({
    // The one collection of a profile that covers one.
    collectionTitle: z.string().nullable(),
    collectionSlug: z.string().nullable(),
    collectionSourceKey: z.string().nullable(),
    /** How many collections the profile covers now. */
    coveredCollections: z.int(),
    streamProfileImpl: z.discriminatedUnion('type', [
        RssStreamProfileReadSchema, IptvStreamProfileReadSchema, WebdavStreamProfileReadSchema,
    ]),
})
export type StreamProfileReadView = z.infer<typeof StreamProfileReadViewSchema>
