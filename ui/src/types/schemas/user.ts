import {z} from 'zod'
import {LEVELS} from '../../lib/access'
import {SiteRulesSchema, type SiteRules} from '../../lib/siteRules'

export const UserReadSchema = z.object({
    id: z.number(),
    username: z.string(),
    enabled: z.boolean(),
    mustChangePassword: z.boolean(),
    templateKey: z.string().nullable(),
    administrator: z.boolean(),
    levels: z.record(z.string(), z.enum(LEVELS)),
    /** The Sites the user may use; null: every Site. */
    sites: SiteRulesSchema.nullable(),
    membersOnly: z.boolean(),
    deleteFiles: z.boolean(),
    /** False: the user signs in only through single sign-on. */
    hasPassword: z.boolean(),
    /** The user's name at the single sign-on provider they are linked to. */
    singleSignOn: z.string().nullable(),
    createdBy: z.string().nullable(),
    createdAt: z.coerce.date(),
    lastLoginAt: z.coerce.date().nullable(),
})
export type UserRead = z.infer<typeof UserReadSchema>

export const UserAccountsSettingsReadSchema = z.object({
    enabled: z.boolean(),
    environmentPassword: z.boolean(),
    administrators: z.number(),
})
export type UserAccountsSettingsRead = z.infer<typeof UserAccountsSettingsReadSchema>

export const SingleSignOnSettingsReadSchema = z.object({
    enabled: z.boolean(),
    providerName: z.string().nullable(),
    issuer: z.string().nullable(),
    clientId: z.string().nullable(),
    clientSecretConfigured: z.boolean(),
    scopes: z.string(),
    usernameClaim: z.string(),
    matchUsernames: z.boolean(),
    createUsers: z.boolean(),
    newUserTemplate: z.string(),
    passwords: z.boolean(),
    linkedUsers: z.number(),
})
export type SingleSignOnSettingsRead = z.infer<typeof SingleSignOnSettingsReadSchema>

export const AccessOptionsReadSchema = z.object({
    areas: z.array(z.object({area: z.string(), levels: z.array(z.enum(LEVELS))})),
    templates: z.array(z.object({
        key: z.string(),
        name: z.string(),
        levels: z.record(z.string(), z.enum(LEVELS)),
        deleteFiles: z.boolean(),
    })),
})
export type AccessOptionsRead = z.infer<typeof AccessOptionsReadSchema>
export type AccessTemplate = AccessOptionsRead['templates'][number]

/** A user's access list as the user editor sends it. */
export type UserAccessInput = {
    templateKey: string | null
    levels: Record<string, string>
    sites: SiteRules | null
    membersOnly: boolean
    deleteFiles: boolean
}
