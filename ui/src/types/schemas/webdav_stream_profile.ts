import {z} from 'zod'
import {StreamProfileFieldsReadSchema, StreamProfileFieldsSchema} from './stream_profile_fields'
import {WebdavMetadataFilesReg, WebdavSeasonFoldersReg} from '../stream_profile'
import {WebdavStreamSiteSettingsSchema} from './stream_profile_site'

// ---------- Strict request (create/update) ----------
const WebdavStreamProfileBaseSchema = StreamProfileFieldsSchema.extend({
    seasonFolders: z.enum(WebdavSeasonFoldersReg.values).default('season'),
    metadataFiles: z.enum(WebdavMetadataFilesReg.values).default('nfo_and_artwork'),
    episodeExtras: z.boolean().default(false),
    sites: z.array(WebdavStreamSiteSettingsSchema).default([]),
})

export const WebdavStreamProfileCreateSchema = WebdavStreamProfileBaseSchema.extend({
    collectionId: z.int(),
})
export type WebdavStreamProfileCreateIn = z.input<typeof WebdavStreamProfileCreateSchema>
export type WebdavStreamProfileCreateOut = z.output<typeof WebdavStreamProfileCreateSchema>

export const WebdavStreamProfileUpdateSchema = WebdavStreamProfileBaseSchema
export type WebdavStreamProfileUpdateIn = z.input<typeof WebdavStreamProfileUpdateSchema>
export type WebdavStreamProfileUpdateOut = z.output<typeof WebdavStreamProfileUpdateSchema>

export const WebdavStreamProfileReadSchema = StreamProfileFieldsReadSchema.extend({
    type: z.literal('webdav'),
    seasonFolders: z.enum(WebdavSeasonFoldersReg.values),
    metadataFiles: z.enum(WebdavMetadataFilesReg.values),
    episodeExtras: z.boolean(),
    sharePath: z.string(),
})
export type WebdavStreamProfileRead = z.infer<typeof WebdavStreamProfileReadSchema>
