/**
 * Subset of the backend VODLoft settings
 *
 * Only exposes things here that React might actually need (ignores secrets or backend-only config)
 */
import {z} from 'zod'
import {CollectionContractsSchema} from './collection_contract'
import {ApiDateTimeSchema} from './datetime'

export const _PublicSessionConfigSchema = z.object({
    ttlSeconds: z.int(),
})

export const _PublicAdminAuthSchema = z.object({
    enabled: z.boolean(),
})

export const _PublicUserAccountsSchema = z.object({
    enabled: z.boolean(),
})

/** This VODLoft is the public demo, which downloads nothing and starts over every hour. */
export const _PublicDemoSchema = z.object({
    /** When it starts over next. */
    nextReset: ApiDateTimeSchema,
})

export const ConfigPublicSchema = z.object({
    appVersion: z.string(),
    loginSession: _PublicSessionConfigSchema,
    adminAuth: _PublicAdminAuthSchema,
    userAccounts: _PublicUserAccountsSchema,
    /** What each collection type calls its seasons and episodes. */
    collectionContracts: CollectionContractsSchema,
    /** Set when this VODLoft is the public demo. */
    demo: _PublicDemoSchema.nullable(),
})
export type ConfigPublic = z.infer<typeof ConfigPublicSchema>