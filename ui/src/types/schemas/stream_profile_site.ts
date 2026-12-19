import {z} from 'zod'
import {PreferredFormatReg} from '../local_media_profile'
import {RssHlsOutputModes, RssVideoOutputModeReg} from '../stream_profile'
import {SiteOptionsSchema} from './download_profile'
import {EpisodeTagReadSchema} from './source'

// ---------- What a stream profile does on one Site of its collection ----------
// A collection can hold the links of several Sites, and each Site offers its own choices, so every setting whose
// choices come from a Site is kept per Site. Their defaults come from the Site (the site options), not from Zod.
export const StreamSiteSettingsSchema = z.object({
    siteKey: z.string().min(1),
    useDownloads: z.boolean(),
    useSourceStream: z.boolean(),
    preferredFormat: z.enum(PreferredFormatReg.values).refine(
        (value) => value !== 'format_hls',
        {message: 'HLS is a Local Media Profile download format, not a Stream Profile preferred format'},
    ),
    preferExactMatch: z.boolean(),
    epIdTypeList: z.array(z.string()).min(1, 'Choose at least one episode type'),
    streamLiveEpisodes: z.boolean(),
    proxySourceStream: z.boolean(),
})
export type StreamSiteSettings = z.output<typeof StreamSiteSettingsSchema> & {videoOutputMode?: string | null}

const sourcesChosen = (value: {useDownloads: boolean; useSourceStream: boolean}, ctx: z.RefinementCtx) => {
    if (!value.useDownloads && !value.useSourceStream) {
        ctx.addIssue({code: 'custom', path: ['useDownloads'], message: 'Serve episodes from their downloads, the stream or both'})
    }
}

export const RssStreamSiteSettingsSchema = StreamSiteSettingsSchema.extend({
    videoOutputMode: z.enum(RssVideoOutputModeReg.values).nullable(),
}).superRefine((value, ctx) => {
    sourcesChosen(value, ctx)
    const audioOnly = value.preferredFormat === 'format_audio_only'
    if (audioOnly && value.videoOutputMode !== null) {
        ctx.addIssue({code: 'custom', path: ['videoOutputMode'], message: 'Audio-only Stream Profiles cannot have a video output mode'})
    }
    if (!audioOnly && value.videoOutputMode === null) {
        ctx.addIssue({code: 'custom', path: ['videoOutputMode'], message: 'Video Stream Profiles require a video output mode'})
    }
    if (!value.streamLiveEpisodes) return
    if (audioOnly) {
        ctx.addIssue({code: 'custom', path: ['streamLiveEpisodes'], message: 'Live episode streaming requires a video preferred format'})
    } else if (!RssHlsOutputModes.has(value.videoOutputMode ?? '')) {
        ctx.addIssue({code: 'custom', path: ['streamLiveEpisodes'], message: 'Live episode streaming requires an HLS video output mode'})
    }
})

export const IptvStreamSiteSettingsSchema = StreamSiteSettingsSchema.superRefine((value, ctx) => {
    sourcesChosen(value, ctx)
    if (value.streamLiveEpisodes && value.preferredFormat === 'format_audio_only') {
        ctx.addIssue({code: 'custom', path: ['streamLiveEpisodes'], message: 'Live episode streaming requires a video preferred format'})
    }
})

// A share lists whole files, so only downloads, and never live episodes.
export const WebdavStreamSiteSettingsSchema = StreamSiteSettingsSchema.extend({
    useDownloads: z.literal(true),
    useSourceStream: z.literal(false),
    streamLiveEpisodes: z.literal(false),
})

// ---------- Lenient output (read) ----------
export const StreamSiteSettingsReadSchema = z.looseObject({
    siteKey: z.string(),
    useDownloads: z.boolean(),
    useSourceStream: z.boolean(),
    preferredFormat: z.string(),
    preferExactMatch: z.boolean(),
    epIdTypeList: z.array(z.string()),
    streamLiveEpisodes: z.boolean(),
    proxySourceStream: z.boolean(),
    videoOutputMode: z.string().nullable().default(null),
})
export type StreamSiteSettingsRead = z.infer<typeof StreamSiteSettingsReadSchema>

// ---------- What the form shows for a collection's Sites ----------
/** Every setting whose choices come from a Site, in the order the form shows them. */
export const STREAM_SITE_SETTINGS = [
    'sources', 'preferredFormat', 'epIdTypeList', 'preferExactMatch', 'videoOutputMode', 'proxySourceStream',
    'streamLiveEpisodes',
] as const
export type StreamSiteSetting = typeof STREAM_SITE_SETTINGS[number]

const SettingPlaceSchema = z.object({
    /** Shown once, above the Site sections, for every Site. */
    shared: z.boolean(),
    /** Otherwise shown in the sections of these Sites; neither means no Site has a choice. */
    siteKeys: z.array(z.string()),
})
export type SettingPlace = z.infer<typeof SettingPlaceSchema>

export const StreamSiteOptionsSchema = SiteOptionsSchema.extend({
    siteIcon: z.string().nullable().default(null),
    siteInitials: z.string(),
    /** What the profile can choose on the Site, per setting; a setting with one choice is not shown for it. */
    choices: z.object({
        sources: z.array(z.enum(['downloads', 'stream'])),
        preferredFormat: z.array(z.string()),
        epIdTypeList: z.array(z.string()),
        preferExactMatch: z.array(z.boolean()),
        videoOutputMode: z.array(z.string()),
        proxySourceStream: z.array(z.boolean()),
        streamLiveEpisodes: z.array(z.boolean()),
    }),
    /** The Site's episode types, named as the collection names its episodes. */
    episodeTags: z.array(EpisodeTagReadSchema),
    /** What a new profile starts with on the Site; for a saved profile, its row there. */
    defaults: StreamSiteSettingsReadSchema,
})
export type StreamSiteOptions = z.infer<typeof StreamSiteOptionsSchema>

export const StreamProfileSiteOptionsSchema = z.object({
    sites: z.array(StreamSiteOptionsSchema),
    layout: z.object(Object.fromEntries(STREAM_SITE_SETTINGS.map((name) => [name, SettingPlaceSchema])) as Record<StreamSiteSetting, typeof SettingPlaceSchema>),
    /** What the form says of the Sites that can't stream. */
    note: z.string().nullable().default(null),
})
export type StreamProfileSiteOptions = z.infer<typeof StreamProfileSiteOptionsSchema>
