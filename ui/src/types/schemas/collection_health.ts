import {z} from 'zod'

/** The checks of the collection health check, each by the kind of issue it finds. */
export const HealthIssueKindSchema = z.enum(['moves', 'new_lists', 'creators'])
export type HealthIssueKind = z.infer<typeof HealthIssueKindSchema>

/** The checks of the collection health check, which are on, and how many suggestions the user put away. */
export const HealthChecksSchema = z.object({
    checks: z.array(z.object({kind: HealthIssueKindSchema, title: z.string(), on: z.boolean()})),
    dismissed: z.number(),
})
export type HealthChecks = z.infer<typeof HealthChecksSchema>
