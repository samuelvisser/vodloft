import {z} from 'zod'
import {ChangePreviewSchema} from './change_preview'

export const EpisodeMoveOutcomeSchema = z.enum([
    'move', 'replace', 'target_has_file', 'path_taken', 'same_path', 'file_missing', 'busy', 'not_allowed',
])
export type EpisodeMoveOutcome = z.infer<typeof EpisodeMoveOutcomeSchema>

export const LocalMediaProfileMoveEpisodeSchema = z.looseObject({
    mediaDownloadId: z.int(),
    episodeId: z.int(),
    episodeSlug: z.string(),
    episodeTitle: z.string(),
    outcome: EpisodeMoveOutcomeSchema,
    sourcePath: z.string(),
    destinationPath: z.string().nullish(),
})
export type LocalMediaProfileMoveEpisode = z.infer<typeof LocalMediaProfileMoveEpisodeSchema>

export const LocalMediaProfileMoveDownloadProfileSchema = z.looseObject({
    id: z.int(),
    enableProfile: z.boolean(),
    deleteOlderEpisodes: z.boolean(),
})

export const LocalMediaProfileMoveCollectionSchema = z.looseObject({
    collectionId: z.int(),
    collectionSlug: z.string(),
    collectionTitle: z.string(),
    inScope: z.boolean(),
    /** Whether the target is for this type of Collection. */
    typeOffered: z.boolean(),
    /** Whether the target is offered for the Collection's Site. */
    siteOffered: z.boolean(),
    /** Whether the target's chosen creators and collections let it be offered for the Collection. */
    chosenOffered: z.boolean(),
    blocked: z.boolean(),
    canMoveDownloadProfile: z.boolean(),
    retentionAtRisk: z.int(),
    sourceDownloadProfiles: z.array(LocalMediaProfileMoveDownloadProfileSchema),
    targetDownloadProfiles: z.array(LocalMediaProfileMoveDownloadProfileSchema),
    episodes: z.array(LocalMediaProfileMoveEpisodeSchema),
})
export type LocalMediaProfileMoveCollection = z.infer<typeof LocalMediaProfileMoveCollectionSchema>

/** What moving a profile's episodes does: its effects are the files that get another path, by collection. */
export const LocalMediaProfileMovePreviewSchema = ChangePreviewSchema.extend({
    target: z.looseObject({id: z.int(), slug: z.string(), name: z.string()}),
    collections: z.array(LocalMediaProfileMoveCollectionSchema),
})
export type LocalMediaProfileMovePreview = z.infer<typeof LocalMediaProfileMovePreviewSchema>
