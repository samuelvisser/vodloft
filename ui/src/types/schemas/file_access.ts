import {z} from 'zod'

/** What the commands for files VODLoft may not change are made from. */
export const FileAccess = z.object({
    /** The user and group VODLoft runs as, such as "1000:1000". */
    user: z.string(),
    /** The user and group all of the files belong to, when VODLoft could run as those instead. */
    owner: z.string().nullable(),
    /** Whether VODLoft runs in a container, whose paths these are. */
    container: z.boolean(),
    /** The downloads they belong to, when the user wanted those deleted: then the commands delete the files, instead of
     *  giving VODLoft access. */
    deletes: z.array(z.number()).nullable(),
    /** The files, and their folders where VODLoft may not write in those and needs to. */
    paths: z.array(z.string()),
    /** Folders that belong to these downloads with everything in them, such as an HLS bundle's. */
    bundles: z.array(z.string()),
})
export type FileAccess = z.infer<typeof FileAccess>

/** Why something the user started was refused. ``access`` is there when VODLoft may not change the files. */
export type Refusal = {error: string, access?: FileAccess}
