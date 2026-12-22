import {z} from 'zod';
import {EpisodePublishStatus} from "../episode";
import {ApiDateTimeSchema} from "./datetime";
import {RetentionFields, SiteReadSchema, SourcedFields} from "./source";


const EpisodeBaseSchema = z.object({
    publishStatus: z.enum(EpisodePublishStatus),
    wentLiveDate: z.date().optional(),
    publishedDate: z.date().optional(),
    title: z.string(),
    description: z.string(),
})

export const EpisodeCreateSchema = EpisodeBaseSchema.extend({
    collectionId: z.int(),
    index: z.number(),
    slug: z.string(),
})
export type EpisodeCreateIn = z.input<typeof EpisodeCreateSchema>
export type EpisodeCreateOut = z.output<typeof EpisodeCreateSchema>

export const EpisodeUpdateSchema = EpisodeBaseSchema
export type EpisodeUpdateIn = z.input<typeof EpisodeUpdateSchema>
export type EpisodeUpdateOut = z.output<typeof EpisodeUpdateSchema>

export const EpisodeReadSchema = z.looseObject({
    id: z.int(),
    ...SourcedFields,
    uuid: z.string(),
    collectionId: z.int(),
    seasonId: z.int(),
    index: z.number(),
    episodeIdentifier: z.string(),
    sourceNumber: z.string().nullable(),
    episodeType: z.string().nullable(),
    episodeExtraType: z.string().nullable(),
    episodeNumber: z.string().nullable(),
    episodeSubNumber: z.string().nullable(),
    episodeLabel: z.string(),
    slug: z.string(),
    title: z.string(),
    publishStatus: z.union([z.enum(EpisodePublishStatus), z.string()]),
    drmProtected: z.boolean(),
    ...RetentionFields,
    removedFromSource: z.boolean(),
    downloadDelayPassed: z.boolean(),
    downloadDelayReadyAt: ApiDateTimeSchema.nullable(),
    description: z.string().nullable(),
    sharingUrl: z.string(),
    site: SiteReadSchema.nullable().optional(),
    duration: z.number(),
    backgroundImagePath: z.string().nullable().optional(),
    thumbnailLandscapePath: z.string().nullable().optional(),
    thumbnailPortraitPath: z.string().nullable().optional(),
    thumbnailSquarePath: z.string().nullable().optional(),
    wentLiveDate: ApiDateTimeSchema.nullable(),
    publishedDate: ApiDateTimeSchema.nullable().optional(),
    scheduledDate: ApiDateTimeSchema.nullable().optional(),
    metadataRefreshedAt: ApiDateTimeSchema.nullable().optional(),
    createdAt: ApiDateTimeSchema,
    updatedAt: ApiDateTimeSchema,
})
export type EpisodeRead = z.infer<typeof EpisodeReadSchema>

/** Another episode of the same video in the collection: its place in another season, with files of its own. */
export const SameVideoEpisodeSchema = z.object({
    id: z.int(),
    slug: z.string(),
    seasonId: z.int(),
    seasonName: z.string(),
    episodeIdentifier: z.string(),
})
export type SameVideoEpisode = z.infer<typeof SameVideoEpisodeSchema>

export const EpisodeReadViewSchema = z.object({
    id: z.int(),
    ...SourcedFields,
    collectionId: z.int(),
    seasonId: z.int(),
    index: z.number(),
    episodeIdentifier: z.string(),
    sourceNumber: z.string().nullable(),
    episodeType: z.string().nullable(),
    episodeExtraType: z.string().nullable(),
    episodeNumber: z.string().nullable(),
    episodeSubNumber: z.string().nullable(),
    episodeLabel: z.string(),
    slug: z.string(),
    title: z.string(),
    duration: z.number(),
    publishedDate: ApiDateTimeSchema.nullable(),
    publishStatus: z.union([z.enum(EpisodePublishStatus), z.string()]),
    drmProtected: z.boolean(),
    ...RetentionFields,
    removedFromSource: z.boolean(),
    thumbnailLandscapePath: z.string().nullable().optional(),
    thumbnailPortraitPath: z.string().nullable().optional(),
    thumbnailSquarePath: z.string().nullable().optional(),
    /** In a list of every season's episodes, which shows each video once: the video's episodes in other seasons. */
    sameVideo: z.array(SameVideoEpisodeSchema).default([]),
})
export type EpisodeReadView = z.infer<typeof EpisodeReadViewSchema>


export const EpisodeReadViewPageSchema = z.object({
    items: EpisodeReadViewSchema.array(),
    limit: z.int().positive(),
    total: z.int().nonnegative(),
    collectionTotal: z.int().nonnegative(),
    /** The collection's episodes that need an access VODLoft does not have. */
    lockedTotal: z.int().nonnegative().optional().default(0),
    nextCursor: z.string().nullable().optional(),
    previousCursor: z.string().nullable().optional(),
    hasMore: z.boolean(),
    hasPrevious: z.boolean().optional(),
    revision: z.string(),
})
export type EpisodeReadViewPage = z.infer<typeof EpisodeReadViewPageSchema>


export const EpisodeIndexedActivityReadSchema = z.object({
    id: z.int(),
    title: z.string(),
    slug: z.string(),
    collectionTitle: z.string(),
    collectionSlug: z.string(),
    indexedAt: ApiDateTimeSchema,
})
export type EpisodeIndexedActivityRead = z.infer<typeof EpisodeIndexedActivityReadSchema>
