import {z} from 'zod'
import {TaskOperationReadSchema} from './operation'
import {SeveritySchema} from './attention'
import {ApiDateTimeSchema} from './datetime'


export const FrontendPullVersionSchema = z.object({
  appVersion: z.string(),
  /** The Docker build running; empty outside one. */
  buildId: z.string().default(''),
})

/** How something the viewer started ended, shown once on whichever page of theirs sees it first. */
export const ToastReadSchema = z.object({
  id: z.number(),
  kind: z.string(),
  severity: SeveritySchema,
  title: z.string(),
  body: z.string(),
  url: z.string().nullable(),
  /** What its buttons need, by kind, such as a Quick download's file. */
  data: z.record(z.string(), z.unknown()),
  occurredAt: ApiDateTimeSchema,
})
export type ToastRead = z.infer<typeof ToastReadSchema>

export const FrontendPullDataSchema = z.object({
  operations: TaskOperationReadSchema.array(),
  toasts: ToastReadSchema.array(),
})

export const FrontendPullReadSchema = FrontendPullVersionSchema.extend({
  mode: z.enum(['slow', 'fast']),
  data: FrontendPullDataSchema,
})

export type FrontendPullData = z.infer<typeof FrontendPullDataSchema>
export type FrontendPullRead = z.infer<typeof FrontendPullReadSchema>
