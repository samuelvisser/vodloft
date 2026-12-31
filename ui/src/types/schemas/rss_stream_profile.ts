import {z} from 'zod'
import {StreamProfileFieldsReadSchema, StreamProfileFieldsSchema} from './stream_profile_fields'
import {RssStreamSiteSettingsSchema} from './stream_profile_site'

// ---------- Strict request (create/update) ----------
const RssStreamProfileBaseSchema = StreamProfileFieldsSchema.extend({
    sites: z.array(RssStreamSiteSettingsSchema).default([]),
})

const RssStreamProfileCreateFieldsSchema = RssStreamProfileBaseSchema.extend({
    collectionId: z.int(),
    feedUrl: z.string().optional(),
})

export const RssStreamProfileCreateSchema = RssStreamProfileCreateFieldsSchema
export type RssStreamProfileCreateIn = z.input<typeof RssStreamProfileCreateSchema>
export type RssStreamProfileCreateOut = z.output<typeof RssStreamProfileCreateSchema>

// Sent together with its new collection, which has no id yet.
export const RssStreamProfileBundleSchema = RssStreamProfileCreateFieldsSchema.omit({collectionId: true})

export const RssStreamProfileUpdateSchema = RssStreamProfileBaseSchema.extend({
    feedUrl: z.string().min(1),
})
export type RssStreamProfileUpdateIn = z.input<typeof RssStreamProfileUpdateSchema>
export type RssStreamProfileUpdateOut = z.output<typeof RssStreamProfileUpdateSchema>

export const RssStreamProfileReadSchema = StreamProfileFieldsReadSchema.extend({
    type: z.literal('rss'),
    feedUrl: z.string(),
})
export type RssStreamProfileRead = z.infer<typeof RssStreamProfileReadSchema>
