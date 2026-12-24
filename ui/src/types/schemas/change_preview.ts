import {z} from 'zod'
import {NamesSchema} from './source'

/** What a change would do before it is made, as every preview answers it: its effects in fixed categories, the
 * setting changes that cause it, what it waits for, and the fingerprint saving sends back. Each kind of change extends
 * ``ChangePreviewSchema`` with what only it says, so the same consequence reads the same everywhere. */

/** One episode that gets a new number. */
export const IdentificationChangeSchema = z.object({title: z.string(), before: z.string(), after: z.string()})
export type IdentificationChange = z.infer<typeof IdentificationChangeSchema>

/** What a save does to the files of one Local Media Profile. */
export const ProfileFilesChangeSchema = z.object({name: z.string(), filesRenamed: z.number(), metadataRewritten: z.number()})
export type ProfileFilesChange = z.infer<typeof ProfileFilesChangeSchema>

/** What a save does to what one Download Profile downloads and keeps. */
export const DownloadProfileChangeSchema = z.object({
    name: z.string(),
    /** Downloads on disk its cleanup would delete, which it would not have before. */
    removed: z.number().default(0),
    /** Their episodes' titles, newest first. */
    removedTitles: z.array(z.string()).default([]),
    /** Other downloads on disk its filters would leave out; they stay until someone deletes them. */
    noLongerWanted: z.number().default(0),
    /** Episodes it would download that it does not download now. */
    newlyWanted: z.number().default(0),
})
export type DownloadProfileChange = z.infer<typeof DownloadProfileChangeSchema>

/** A downloaded file that gets another path; no new path when only doing it tells, such as with a custom index. */
export const MovedFileSchema = z.object({title: z.string(), fromPath: z.string(), toPath: z.string().nullable().default(null)})
export type MovedFile = z.infer<typeof MovedFileSchema>

/** A downloaded file that a change deletes. */
export const DeletedFileSchema = z.object({title: z.string(), path: z.string()})
export type DeletedFile = z.infer<typeof DeletedFileSchema>

/** The videos of one list that move to another season of their collection. */
export const MovedPartSchema = z.object({
    /** What they are of, such as the list that holds them in their new season. */
    label: z.string(),
    names: NamesSchema,
    count: z.number(),
    toSeason: z.string(),
    /** The titles of the videos, newest first. */
    examples: z.array(z.string()),
    /** Downloaded files that get another path in their new season. */
    filesMoved: z.number().default(0),
    files: z.array(MovedFileSchema).default([]),
})
export type MovedPart = z.infer<typeof MovedPartSchema>

/** The downloaded files of one collection that get another path where they are, such as under a new template. */
export const RenamedFilesSchema = z.object({collection: z.string(), count: z.number(), files: z.array(MovedFileSchema).default([])})
export type RenamedFiles = z.infer<typeof RenamedFilesSchema>

/** Videos or episodes a change touches: how many, and their titles, newest first. */
export const VideosSchema = z.object({count: z.number().default(0), examples: z.array(z.string()).default([])})
export type Videos = z.infer<typeof VideosSchema>
const noVideos = {count: 0, examples: []}

/** What a change does, by category, in the order a review shows them. A category it does not touch is empty. */
export const EffectsSchema = z.object({
    newSeasons: z.array(z.string()).default([]),
    deletedSeasons: z.array(z.string()).default([]),
    /** Videos that move to another season, with their files. */
    moved: z.array(MovedPartSchema).default([]),
    /** Of those, the downloads that already waited to move before this change. */
    alreadyWaiting: VideosSchema.default(noVideos),
    /** Every episode that gets a new number, newest first. */
    renumbered: z.array(IdentificationChangeSchema).default([]),
    renamed: z.array(RenamedFilesSchema).default([]),
    profileFiles: z.array(ProfileFilesChangeSchema).default([]),
    downloads: z.array(DownloadProfileChangeSchema).default([]),
    /** New videos that join the collection. What each Download Profile downloads of them is in ``downloads``. */
    joining: z.number().default(0),
    /** Of those, the ones VODLoft could not look up yet, so it cannot tell whether a Download Profile downloads them. */
    joiningUnknown: z.number().default(0),
    leaving: VideosSchema.default(noVideos),
    /** Episodes that go while their video stays in another season. */
    extra: VideosSchema.default(noVideos),
    deletedFiles: VideosSchema.extend({
        profiles: z.array(z.string()).default([]),
        /** Every file, newest first. */
        files: z.array(DeletedFileSchema).default([]),
    }).default({...noVideos, profiles: [], files: []}),
})
export type Effects = z.infer<typeof EffectsSchema>

/** One setting change that causes the change, as it was and is now, by where it is changed. */
export const MoveCauseSchema = z.object({
    origin: z.enum(['seasons', 'collection', 'movie']),
    setting: z.string(),
    before: z.union([z.string(), z.array(z.string())]).nullable(),
    after: z.union([z.string(), z.array(z.string())]).nullable(),
    /** For a setting of one thing in the collection, such as one of its lists: that thing. */
    subjectId: z.number().nullable().default(null),
    subjectTitle: z.string().nullable().default(null),
})
export type MoveCause = z.infer<typeof MoveCauseSchema>
export type MoveCauseOrigin = MoveCause['origin']

/** What a preview waits for, such as a listing a saved change started, and the task it waits for. */
export const BusySchema = z.object({text: z.string(), operationId: z.string().nullable().default(null)})
export type Busy = z.infer<typeof BusySchema>

export const ChangePreviewSchema = z.object({
    effects: EffectsSchema.default(EffectsSchema.parse({})),
    causes: z.array(MoveCauseSchema).default([]),
    /** What the preview waits for; the effects are empty meanwhile. */
    busy: BusySchema.nullable().default(null),
    /** The work saving stops, and starts again with what the change needs. */
    replaces: z.array(z.string()).default([]),
    /** Why saving is refused: the files moving to another disk do not fit there. */
    noRoom: z.string().nullable().default(null),
    /** What saving sends back: it is refused when the change would now do something else that matters. */
    fingerprint: z.string().default(''),
})
export type ChangePreview = z.infer<typeof ChangePreviewSchema>

/** Whether a change does nothing anyone would notice. */
export function effectsEmpty(effects: Effects): boolean {
    return effects.newSeasons.length === 0 && effects.deletedSeasons.length === 0 && effects.moved.length === 0
        && effects.renumbered.length === 0 && effects.renamed.length === 0
        && effects.profileFiles.every((profile) => profile.filesRenamed === 0 && profile.metadataRewritten === 0)
        && effects.downloads.every((profile) => !profile.removed && !profile.noLongerWanted && !profile.newlyWanted)
        && effects.joining === 0 && effects.leaving.count === 0 && effects.extra.count === 0 && effects.deletedFiles.count === 0
}
