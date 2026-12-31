import {z} from 'zod'
import {refineStreamScope, StreamProfileFieldsReadSchema, StreamProfileFieldsSchema} from './stream_profile_fields'
import {WebdavMetadataFilesReg, WebdavSeasonFoldersReg} from '../stream_profile'
import {WebdavStreamSiteSettingsSchema} from './stream_profile_site'

// ---------- Strict request (create/update) ----------
const WebdavStreamProfileBaseSchema = StreamProfileFieldsSchema.extend({
    // A share usually holds every collection, a show folder each.
    scope: StreamProfileFieldsSchema.shape.scope.unwrap().default('all'),
    seasonFolders: z.enum(WebdavSeasonFoldersReg.values).default('season'),
    metadataFiles: z.enum(WebdavMetadataFilesReg.values).default('nfo_and_artwork'),
    episodeExtras: z.boolean().default(false),
    // A media player asks for a user name and password, so a share signs in unless the user says otherwise.
    requireSignIn: StreamProfileFieldsSchema.shape.requireSignIn.unwrap().default(true),
    sites: z.array(WebdavStreamSiteSettingsSchema).default([]),
})

export const WebdavStreamProfileCreateSchema = WebdavStreamProfileBaseSchema.superRefine(refineStreamScope)
export type WebdavStreamProfileCreateIn = z.input<typeof WebdavStreamProfileCreateSchema>
export type WebdavStreamProfileCreateOut = z.output<typeof WebdavStreamProfileCreateSchema>

export const WebdavStreamProfileUpdateSchema = WebdavStreamProfileBaseSchema.superRefine(refineStreamScope)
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
