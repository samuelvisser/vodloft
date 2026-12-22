import {z} from 'zod'
import {StreamProfileFieldsReadSchema, StreamProfileFieldsSchema} from './stream_profile_fields'
import {IptvBetweenLiveEpisodesReg} from '../stream_profile'
import {IptvStreamSiteSettingsSchema} from './stream_profile_site'

// ---------- Strict request (create/update) ----------
const IptvStreamProfileBaseSchema = StreamProfileFieldsSchema.extend({
    sites: z.array(IptvStreamSiteSettingsSchema).default([]),
    // Empty takes the number after the owner's highest channel.
    channelNumber: z.int().min(1).max(99999).nullable().default(null),
    // Empty uses the collection's Site name.
    channelGroup: z.string().trim().nullable().default(null),
    betweenLiveEpisodes: z.enum(IptvBetweenLiveEpisodesReg.values).default('newest_episode'),
    catchUpDays: z.int('Enter a whole number of days').min(1).max(30).default(7),
    listEpisodes: z.boolean().default(false),
})

const validateLive = (
    value: {sites: {streamLiveEpisodes: boolean}[]; betweenLiveEpisodes: string},
    ctx: z.RefinementCtx,
) => {
    if (value.betweenLiveEpisodes === 'hide_channel' && !value.sites.some((site) => site.streamLiveEpisodes)) {
        ctx.addIssue({
            code: 'custom',
            path: ['betweenLiveEpisodes'],
            message: 'A channel that is only listed while live needs Stream live episodes, or it is never listed',
        })
    }
}

export const IptvStreamProfileCreateSchema = IptvStreamProfileBaseSchema.extend({
    collectionId: z.int(),
}).superRefine(validateLive)
export type IptvStreamProfileCreateIn = z.input<typeof IptvStreamProfileCreateSchema>
export type IptvStreamProfileCreateOut = z.output<typeof IptvStreamProfileCreateSchema>

export const IptvStreamProfileUpdateSchema = IptvStreamProfileBaseSchema.superRefine(validateLive)
export type IptvStreamProfileUpdateIn = z.input<typeof IptvStreamProfileUpdateSchema>
export type IptvStreamProfileUpdateOut = z.output<typeof IptvStreamProfileUpdateSchema>

export const IptvStreamProfileReadSchema = StreamProfileFieldsReadSchema.extend({
    type: z.literal('iptv'),
    channelNumber: z.int(),
    channelGroup: z.string().nullable(),
    betweenLiveEpisodes: z.enum(IptvBetweenLiveEpisodesReg.values),
    catchUpDays: z.int(),
    listEpisodes: z.boolean(),
    playlistPath: z.string(),
    guidePath: z.string(),
    episodesPath: z.string(),
})
export type IptvStreamProfileRead = z.infer<typeof IptvStreamProfileReadSchema>
