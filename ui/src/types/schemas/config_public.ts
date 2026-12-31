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
    /** The OpenID Connect provider users may sign in through, when there is one. */
    singleSignOn: z.object({
        /** What the sign-in button says. */
        label: z.string(),
        /** False: only administrators still sign in with a password. */
        passwords: z.boolean(),
    }).nullable(),
})

/** This VODLoft is the public demo, which downloads nothing and starts over every hour. */
/** Why the demo keeps each of these as it is, in the words the API refuses with. */
export const _PublicDemoLocksSchema = z.object({
    settings: z.string(),
    accounts: z.string(),
    signIns: z.string(),
    notifications: z.string(),
    ytdlp: z.string(),
    startOver: z.string(),
    uploads: z.string(),
    logs: z.string(),
    schedules: z.string(),
    outputPaths: z.string(),
})
export type DemoLocks = z.infer<typeof _PublicDemoLocksSchema>

export const _PublicDemoSchema = z.object({
    /** When it starts over next. */
    nextReset: ApiDateTimeSchema,
    /** Why each part a visitor can't change stays as it is, for the controls the UI locks. */
    locks: _PublicDemoLocksSchema,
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