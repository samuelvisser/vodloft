import {z} from 'zod'
import {ApiDateTimeSchema} from './datetime'
import {TaskOperationReadSchema} from './operation'
import {NamesSchema, ResolvedLinkReadSchema} from './source'

export const QUICK_QUALITIES = [2160, 1440, 1080, 720, 480] as const
export const QUICK_CODECS = ['h264', 'h265', 'vp9', 'av1'] as const
export const MP3_BITRATES = [320, 192, 128] as const

export type QuickQuality = typeof QUICK_QUALITIES[number]
export type QuickCodec = typeof QUICK_CODECS[number]
export type Mp3Bitrate = typeof MP3_BITRATES[number]

export type QuickChoice = {
    kind: 'video' | 'audio'
    /** A height; null is Best. */
    quality: QuickQuality | null
    container: 'mp4' | 'mkv'
    /** null is Auto. */
    codec: QuickCodec | null
    audioFormat: 'm4a' | 'mp3'
    audioBitrate: Mp3Bitrate | null
    embedMetadata: boolean
    embedArtwork: boolean
}

const QuickCodecOptionSchema = z.object({
    codec: z.string(),
    sizeBytes: z.number().nullable().optional(),
})

export const QuickVideoOptionSchema = z.object({
    quality: z.number().nullable().optional(),
    sizeBytes: z.number().nullable().optional(),
    codec: z.string().nullable().optional(),
    codecs: z.array(QuickCodecOptionSchema).default([]),
})
export type QuickVideoOption = z.infer<typeof QuickVideoOptionSchema>

export const QuickAudioOptionSchema = z.object({
    audioFormat: z.enum(['m4a', 'mp3']),
    bitrate: z.number().nullable().optional(),
    sizeBytes: z.number().nullable().optional(),
})
export type QuickAudioOption = z.infer<typeof QuickAudioOptionSchema>

/** A collection's link: its videos download into one ZIP file. */
export const QuickCollectionSchema = z.object({
    /** What the collection's Site calls one of its videos. */
    mediaNames: NamesSchema,
    /** One list, such as a playlist: a number of its videos is the first in its order, not the newest. */
    inListOrder: z.boolean(),
    /** The most videos of one collection the rules in Settings allow. */
    maxItems: z.number().nullable().optional(),
    examples: z.array(z.object({
        title: z.string(),
        publishedAt: ApiDateTimeSchema.nullable().optional(),
        duration: z.number().nullable().optional(),
    })).default([]),
})
export type QuickCollection = z.infer<typeof QuickCollectionSchema>

export const QuickDownloadOptionsSchema = z.object({
    link: ResolvedLinkReadSchema,
    /** What the download is called: the link's title, or one made from the description of a video without a title of its own. */
    title: z.string(),
    refused: z.string().nullable().optional(),
    formatChoices: z.boolean(),
    /** Video comes in more than one quality: always with format choices, otherwise when the link's stream lists them. */
    qualityChoices: z.boolean().optional().default(false),
    containers: z.array(z.string()),
    videos: z.array(QuickVideoOptionSchema),
    audio: z.array(QuickAudioOptionSchema),
    duration: z.number().nullable().optional(),
    collection: QuickCollectionSchema.nullable().optional(),
})
export type QuickDownloadOptions = z.infer<typeof QuickDownloadOptionsSchema>

export const QuickDownloadReadySchema = z.object({
    id: z.string(),
    title: z.string(),
    fileName: z.string(),
    sizeBytes: z.number(),
    format: z.string(),
    state: z.enum(['ready', 'delivered']),
    createdAt: ApiDateTimeSchema,
    expiresAt: ApiDateTimeSchema,
    deliveredAt: ApiDateTimeSchema.nullable().optional(),
    sourceKey: z.string().nullable().optional(),
    sourceName: z.string().nullable().optional(),
    url: z.string().nullable().optional(),
    kind: z.string().nullable().optional(),
    /** Who asked for it; only for those who see everyone's quick downloads. */
    ownerName: z.string().nullable().optional(),
})
export type QuickDownloadReady = z.infer<typeof QuickDownloadReadySchema>

export const QuickDownloadActiveSchema = z.object({
    operation: TaskOperationReadSchema,
    /** Who asked for it; only for those who see everyone's quick downloads. */
    ownerName: z.string().nullable().optional(),
})

export const QuickDownloadsSchema = z.object({
    active: z.array(QuickDownloadActiveSchema),
    ready: z.array(QuickDownloadReadySchema),
})
export type QuickDownloads = z.infer<typeof QuickDownloadsSchema>

export const QuickDownloadAcceptedSchema = z.looseObject({
    operationId: z.string(),
    quickDownloadId: z.string(),
})

export const QUICK_HISTORY_OUTCOMES = ['working', 'ready', 'downloaded', 'expired', 'discarded', 'canceled', 'failed', 'refused'] as const

export const QuickDownloadHistoryEntrySchema = z.object({
    id: z.number(),
    quickDownloadId: z.string(),
    title: z.string(),
    sourceKey: z.string(),
    sourceName: z.string(),
    url: z.string(),
    format: z.string(),
    /** The choice as the server stored it, with snake_case keys. */
    choice: z.record(z.string(), z.unknown()),
    sizeBytes: z.number().nullable().optional(),
    startedAt: ApiDateTimeSchema,
    finishedAt: ApiDateTimeSchema.nullable().optional(),
    outcome: z.enum(QUICK_HISTORY_OUTCOMES),
    message: z.string().nullable().optional(),
    /** Who asked for it; only for those who see everyone's quick downloads. */
    ownerName: z.string().nullable().optional(),
})
export type QuickDownloadHistoryEntry = z.infer<typeof QuickDownloadHistoryEntrySchema>
