import {z} from 'zod'
import {ChangePreviewSchema} from './change_preview'

export {MoveCauseSchema, MovedPartSchema} from './change_preview'
export type {MoveCause, MoveCauseOrigin, MovedPart} from './change_preview'

/** What the Move action does to a collection: its effects are what moves, the numbering after it and what that does
 * to each Local Media Profile's files; its causes the setting changes that made them wait. */
export const MovePreviewSchema = ChangePreviewSchema.extend({
    slug: z.string(),
    title: z.string(),
    type: z.string(),
    episodeIdentifier: z.string(),
    /** What the collection's settings make its seasons now, in words: why they move when no change was recorded. */
    seasonsPlan: z.string(),
    /** It can number its episodes again: not when it numbers them by date. */
    renumberOffered: z.boolean(),
    /** Files moved, so its files are renamed and their metadata rewritten also when it keeps its numbers. */
    filesFollow: z.boolean(),
})
export type MovePreview = z.infer<typeof MovePreviewSchema>

/** Where an episode is after its Move action moved it. */
export const ReconcileResultSchema = z.object({
    episodeSlug: z.string().nullable().optional(),
    collectionSlug: z.string().nullable().optional(),
})
export type ReconcileResult = z.infer<typeof ReconcileResultSchema>
