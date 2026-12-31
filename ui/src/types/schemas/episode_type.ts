import {z} from 'zod'
import {ChangePreviewSchema} from './change_preview'
import {EpisodeTagReadSchema} from './source'

/** The type of an episode, and the types it can be given on its page. */
export const EpisodeTypesSchema = z.object({
    /** Its type now. */
    tag: z.string(),
    /** The type its Site gives it; picking it again follows the Site once more. */
    siteTag: z.string(),
    /** Whether its type is set by hand. */
    chosen: z.boolean(),
    choices: z.array(EpisodeTagReadSchema),
})
export type EpisodeTypes = z.infer<typeof EpisodeTypesSchema>

/** What giving an episode another type does. */
export const EpisodeTypePreviewSchema = ChangePreviewSchema.extend({
    tag: z.string(),
    /** Why the episode can't get that type, such as a numbering that only gives it an auxiliary number. */
    refusal: z.string().nullable().default(null),
})
export type EpisodeTypePreview = z.infer<typeof EpisodeTypePreviewSchema>

export const episodeTypeFormSchema = z.object({tag: z.string().min(1, 'Pick a type')})
export type EpisodeTypeForm = z.infer<typeof episodeTypeFormSchema>
