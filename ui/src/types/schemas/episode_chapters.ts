import {z} from 'zod'

import {parseChapterTime} from '../../lib/chapterTime'

/** One chapter of a video: where it starts and ends in the video as its Site publishes it, in seconds. */
export const ChapterSchema = z.object({title: z.string(), start: z.number(), end: z.number()})
export type Chapter = z.infer<typeof ChapterSchema>

/** An episode's chapters, as the chapter editor shows them. */
export const EpisodeChaptersSchema = z.object({
    duration: z.number(),
    /** The chapters the episode has in VODLoft: the ones set by hand, or else its Site's. */
    chapters: z.array(ChapterSchema),
    /** The Site's chapters; null while VODLoft does not know them. */
    siteChapters: z.array(ChapterSchema).nullable(),
    edited: z.boolean(),
    siteName: z.string(),
    /** A part of a video split by its chapters has no chapters of its own. */
    editable: z.boolean(),
    /** Downloaded files of the video that may hold its chapters. */
    downloads: z.number(),
})
export type EpisodeChapters = z.infer<typeof EpisodeChaptersSchema>

/** What saving the chapters does to the video's downloaded files. */
export const ChapterFilesPreviewSchema = z.object({
    written: z.array(z.object({name: z.string(), files: z.number()})),
    unchanged: z.number(),
    mayNotWrite: z.boolean(),
})
export type ChapterFilesPreview = z.infer<typeof ChapterFilesPreviewSchema>

export const MAX_CHAPTERS = 500

/** One row of the chapter editor: its start as the user types it, such as 1:02:03, and its title. ``key`` follows
 * the chapter it was opened with, so the review can tell what changed; a new row has none. */
const ChapterRowSchema = z.object({
    key: z.string().default(''),
    title: z.string().trim().min(1, 'Give it a title.').max(200, 'At most 200 characters.'),
    start: z.string().trim().refine((value) => parseChapterTime(value) !== null, 'Use a time such as 1:05 or 1:02:30.'),
})

/** The chapter editor's form, for a video of ``duration`` seconds (0 when not known). */
export function chaptersFormSchema(duration: number) {
    return z.object({
        chapters: z.array(ChapterRowSchema).max(MAX_CHAPTERS, `A video can have ${MAX_CHAPTERS} chapters at most.`).default([]),
    }).superRefine(({chapters}, context) => {
        const seen = new Map<number, number>()
        chapters.forEach((row, index) => {
            const start = parseChapterTime(row.start)
            if (start === null) return
            if (duration > 0 && start >= duration) {
                context.addIssue({code: 'custom', path: ['chapters', index, 'start'], message: 'It starts after the video ends.'})
            } else if (seen.has(start)) {
                context.addIssue({code: 'custom', path: ['chapters', index, 'start'], message: 'Another chapter starts at the same moment.'})
            }
            seen.set(start, index)
        })
    })
}
export type ChaptersFormIn = z.input<ReturnType<typeof chaptersFormSchema>>
export type ChaptersFormOut = z.output<ReturnType<typeof chaptersFormSchema>>
