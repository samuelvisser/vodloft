import {z} from 'zod'

/** The parts that previews of a save have in common: what it does to episodes, files and downloads. Each preview
 * builds its own answer from these, so the same consequence reads the same everywhere. */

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
    removed: z.number(),
    /** Other downloads on disk its filters would leave out; they stay until someone deletes them. */
    noLongerWanted: z.number(),
    /** Episodes it would download that it does not download now. */
    newlyWanted: z.number(),
})
export type DownloadProfileChange = z.infer<typeof DownloadProfileChangeSchema>

/** A downloaded file that gets another path; no new path when only moving it tells, such as with a custom index. */
export const MovedFileSchema = z.object({title: z.string(), fromPath: z.string(), toPath: z.string().nullable().default(null)})
export type MovedFile = z.infer<typeof MovedFileSchema>
