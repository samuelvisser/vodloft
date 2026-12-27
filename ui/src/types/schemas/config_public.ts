/**
 * Subset of the backend VODLoft settings
 *
 * Only exposes things here that React might actually need (ignores secrets or backend-only config)
 */
import {z} from 'zod'
import {CollectionContractsSchema} from './collection_contract'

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

export const ConfigPublicSchema = z.object({
    appVersion: z.string(),
    loginSession: _PublicSessionConfigSchema,
    adminAuth: _PublicAdminAuthSchema,
    userAccounts: _PublicUserAccountsSchema,
    /** What each collection type calls its seasons and episodes. */
    collectionContracts: CollectionContractsSchema,
})
export type ConfigPublic = z.infer<typeof ConfigPublicSchema>