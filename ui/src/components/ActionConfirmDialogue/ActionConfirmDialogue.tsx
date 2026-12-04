import {useEffect, useId, useState, type ReactNode} from 'react'
import {Controller, useForm} from 'react-hook-form'
import {zodResolver} from '@hookform/resolvers/zod'
import {z} from 'zod'
import type {IconProp} from '@fortawesome/fontawesome-svg-core'
import toast from '../../lib/toast'

import type {FrontendOperationDefinition} from '../../lib/operationDefinitions'
import {OperationStartError, useStartOperation} from '../../lib/operations'
import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import SimpleSelect from '../common/SimpleSelect'
import {createSelectRegistry} from '../../utils/selectRegistry'
import {getZodDefaults} from '../../utils/defaultZod'
import NumberInput from '../common/NumberInput'
import {apiUrl} from '../../lib/api'
import EffectsPreview from '../common/ChangePreview/EffectsPreview'

const DeleteOlderThanReg = createSelectRegistry('BulkDeleteOlderThan', {
    all: {label: 'Delete all'},
    days: {label: 'Delete older than days'},
    latest_downloads: {label: 'Delete older than latest downloads'},
})

const DeleteOlderThanSchema = z.object({
    deleteOlderThan: z.enum(['all', 'days', 'latest_downloads']).default('all'),
    deleteOlderThanDays: z.number().int().positive().nullable().default(null),
    deleteOlderThanLatestDownloads: z.number().int().positive().nullable().default(null),
}).superRefine((value, ctx) => {
    if (value.deleteOlderThan === 'days' && value.deleteOlderThanDays === null) {
        ctx.addIssue({code: 'custom', path: ['deleteOlderThanDays'], message: 'Enter a positive number of days.'})
    }
    if (value.deleteOlderThan === 'latest_downloads' && value.deleteOlderThanLatestDownloads === null) {
        ctx.addIssue({
            code: 'custom',
            path: ['deleteOlderThanLatestDownloads'],
            message: 'Enter a positive number of downloads.',
        })
    }
})
type DeleteOlderThanInput = z.input<typeof DeleteOlderThanSchema>
type DeleteOlderThanForm = z.output<typeof DeleteOlderThanSchema>
const deleteOlderThanDefaults = getZodDefaults(DeleteOlderThanSchema)

export type ActionConfirmDialogueLocalMediaProfile = {
    id: number
    label: string
}

type ActionConfirmDialogueProps = {
    open: boolean
    operationDefinition: FrontendOperationDefinition
    requestPath: string
    resourceLabel: string
    title: ReactNode
    children: ReactNode
    onDismiss: () => void
    /** The dialogue closes as soon as the action starts; the page shows the starting state instead. */
    onStartingChange?: (starting: boolean) => void
    icon?: IconProp
    iconTone?: 'default' | 'danger'
    confirmLabel?: ReactNode
    confirmClassName?: string
    disabled?: boolean
    method?: string
    scope_by_local_media_profile?: boolean
    showDeleteOlderThan?: boolean
    localMediaProfiles?: readonly ActionConfirmDialogueLocalMediaProfile[]
    /** The Local Media Profile selected when the dialogue opens, instead of all of them. */
    initialLocalMediaProfileId?: number
    /** More of the request's body, such as a choice the dialogue's content offers. */
    extraBody?: Record<string, unknown>
    /** Where the action says what it would do with the dialogue's choices, before it starts, such as which files it
     * deletes: the dialogue shows it below its choices. */
    previewPath?: string
}

export default function ActionConfirmDialogue({
    open,
    operationDefinition,
    requestPath,
    resourceLabel,
    title,
    children,
    onDismiss,
    onStartingChange,
    icon,
    iconTone = 'default',
    confirmLabel,
    confirmClassName,
    disabled = false,
    method = 'POST',
    scope_by_local_media_profile = false,
    showDeleteOlderThan = false,
    localMediaProfiles = [],
    initialLocalMediaProfileId,
    extraBody,
    previewPath,
}: ActionConfirmDialogueProps) {
    const startOperation = useStartOperation()
    const selectorId = `action-confirm-dialogue-local-media-profile-${useId()}`
    const [starting, setStarting] = useState(false)
    const [localMediaProfileId, setLocalMediaProfileId] = useState('')
    const olderThanId = useId()
    const {control, handleSubmit, reset, setValue, watch, formState: {errors}} = useForm<
        DeleteOlderThanInput, unknown, DeleteOlderThanForm
    >({
        resolver: zodResolver(DeleteOlderThanSchema),
        defaultValues: deleteOlderThanDefaults,
    })
    const deleteOlderThan = watch('deleteOlderThan')
    const localMediaProfileKey = localMediaProfiles.map((profile) => profile.id).join(',')
    const localMediaProfileOptions: Record<string, {label: string}> = {}
    const localMediaProfileValues: string[] = []
    if (localMediaProfiles.length > 1) {
        localMediaProfileOptions.all = {label: 'All Local Media Profiles'}
        localMediaProfileValues.push('all')
    }
    for (const profile of localMediaProfiles) {
        const value = String(profile.id)
        localMediaProfileOptions[value] = {label: profile.label}
        localMediaProfileValues.push(value)
    }
    const localMediaProfileReg = createSelectRegistry(
        'ActionConfirmLocalMediaProfile',
        localMediaProfileOptions,
        localMediaProfileValues,
    )

    useEffect(() => {
        if (!open || !scope_by_local_media_profile) return
        setLocalMediaProfileId(
            initialLocalMediaProfileId !== undefined && localMediaProfiles.some((profile) => profile.id === initialLocalMediaProfileId)
                ? String(initialLocalMediaProfileId)
                : localMediaProfiles.length > 1
                ? 'all'
                : localMediaProfiles[0]
                    ? String(localMediaProfiles[0].id)
                    : '',
        )
    }, [open, scope_by_local_media_profile, localMediaProfileKey, initialLocalMediaProfileId])

    useEffect(() => {
        if (open && showDeleteOlderThan) reset(deleteOlderThanDefaults)
    }, [open, showDeleteOlderThan, reset])

    const dismiss = () => {
        if (!starting) onDismiss()
    }

    /** The request's body for the choices made. */
    const bodyOf = (ageFilter?: DeleteOlderThanForm) => ({
        ...extraBody,
        ...(scope_by_local_media_profile ? {
            localMediaProfileId: localMediaProfileId === 'all' ? null : Number(localMediaProfileId),
        } : {}),
        ...(showDeleteOlderThan && ageFilter ? (
            ageFilter.deleteOlderThan === 'days'
                ? {
                    deleteOlderThan: 'days',
                    deleteOlderThanDays: ageFilter.deleteOlderThanDays,
                }
                : ageFilter.deleteOlderThan === 'latest_downloads'
                    ? {
                        deleteOlderThan: 'latest_downloads',
                        deleteOlderThanLatestDownloads: ageFilter.deleteOlderThanLatestDownloads,
                    }
                    : {deleteOlderThan: 'all'}
        ) : {}),
    })
    // What the action would do with the choices as they are now, once they are complete.
    const ageNow = DeleteOlderThanSchema.safeParse(watch())
    const previewDraft = !open || !previewPath || (scope_by_local_media_profile && !localMediaProfileId)
        || (showDeleteOlderThan && !ageNow.success)
        ? null : JSON.stringify(bodyOf(ageNow.success ? ageNow.data : undefined))

    const submit = async (ageFilter?: DeleteOlderThanForm) => {
        if (
            starting
            || disabled
            || (scope_by_local_media_profile && !localMediaProfileId)
        ) {
            return
        }

        setStarting(true)
        onStartingChange?.(true)
        onDismiss()
        try {
            const base = apiUrl()
            const request: RequestInit = {method}
            if (scope_by_local_media_profile || extraBody) {
                request.headers = {'Content-Type': 'application/json'}
                request.body = JSON.stringify(bodyOf(ageFilter))
            }

            await startOperation(`${base}${requestPath}`, request)
            toast.success(`${operationDefinition.label} started for ${resourceLabel}`)
        } catch (error) {
            const detail = error instanceof OperationStartError ? error.message : undefined
            toast.error(
                `Could not start ${operationDefinition.label.toLowerCase()} for ${resourceLabel}${detail ? `: ${detail}` : ''}`,
            )
        } finally {
            setStarting(false)
            onStartingChange?.(false)
        }
    }

    return (
        <ConfirmDialog
            open={open}
            title={title}
            onDismiss={dismiss}
            icon={icon}
            iconTone={iconTone}
            dismissOnOverlayClick={!starting}
            cancelButton={{disabled: starting}}
            confirmButton={{
                label: starting ? 'Starting…' : (confirmLabel ?? operationDefinition.label),
                onClick: () => showDeleteOlderThan
                    ? handleSubmit(submit)()
                    : submit(),
                className: confirmClassName ?? (iconTone === 'danger' ? 'btn btn-danger' : 'btn btn-primary'),
                disabled: starting
                    || disabled
                    || (scope_by_local_media_profile && !localMediaProfileId),
            }}
        >
            {children}
            {showDeleteOlderThan && (
                <>
                    <div className="form-row">
                        <label htmlFor={`${olderThanId}-mode`}>Delete older than</label>
                        <Controller
                            control={control}
                            name="deleteOlderThan"
                            render={({field}) => (
                                <SimpleSelect
                                    inputId={`${olderThanId}-mode`}
                                    registry={DeleteOlderThanReg}
                                    value={field.value}
                                    isDisabled={starting}
                                    onBlur={field.onBlur}
                                    onChange={(value) => {
                                        field.onChange(value)
                                        setValue('deleteOlderThanDays', value === 'days' ? 30 : null, {shouldValidate: true})
                                        setValue('deleteOlderThanLatestDownloads', value === 'latest_downloads' ? 10 : null, {shouldValidate: true})
                                    }}
                                />
                            )}
                        />
                    </div>
                    {deleteOlderThan === 'days' && (
                        <div className="form-row">
                            <label htmlFor={`${olderThanId}-days`}>Days</label>
                            <Controller
                                control={control}
                                name="deleteOlderThanDays"
                                render={({field}) => (
                                    <NumberInput
                                        id={`${olderThanId}-days`}
                                        min={1}
                                        step={1}
                                        inputMode="numeric"
                                        value={field.value ?? ''}
                                        onChange={(event) => field.onChange(
                                            event.currentTarget.value === '' ? null : Number(event.currentTarget.value)
                                        )}
                                        onBlur={field.onBlur}
                                        ref={field.ref}
                                        disabled={starting}
                                        aria-invalid={!!errors.deleteOlderThanDays}
                                    />
                                )}
                            />
                            {errors.deleteOlderThanDays && (
                                <div className="error" role="alert">{errors.deleteOlderThanDays.message}</div>
                            )}
                            <div className="help">Only episodes published more than this many days ago are selected.</div>
                        </div>
                    )}
                    {deleteOlderThan === 'latest_downloads' && (
                        <div className="form-row">
                            <label htmlFor={`${olderThanId}-count`}>Latest downloads to keep</label>
                            <Controller
                                control={control}
                                name="deleteOlderThanLatestDownloads"
                                render={({field}) => (
                                    <NumberInput
                                        id={`${olderThanId}-count`}
                                        min={1}
                                        step={1}
                                        inputMode="numeric"
                                        value={field.value ?? ''}
                                        onChange={(event) => field.onChange(
                                            event.currentTarget.value === '' ? null : Number(event.currentTarget.value)
                                        )}
                                        onBlur={field.onBlur}
                                        ref={field.ref}
                                        disabled={starting}
                                        aria-invalid={!!errors.deleteOlderThanLatestDownloads}
                                    />
                                )}
                            />
                            {errors.deleteOlderThanLatestDownloads && (
                                <div className="error" role="alert">{errors.deleteOlderThanLatestDownloads.message}</div>
                            )}
                            <div className="help">Keep the latest downloads in the selected Local Media Profile scope. Episodes without downloads do not count.</div>
                        </div>
                    )}
                </>
            )}
            {scope_by_local_media_profile && (
                <div className="form-row">
                    <label htmlFor={selectorId}>Local Media Profile</label>
                    <SimpleSelect
                        inputId={selectorId}
                        registry={localMediaProfileReg}
                        value={localMediaProfileId}
                        isDisabled={starting}
                        onChange={setLocalMediaProfileId}
                    />
                </div>
            )}
            {previewPath && (
                <EffectsPreview
                    path={previewPath} draft={previewDraft} nothing="There is nothing to delete with these choices."
                    failure="VODLoft could not work out what this does."
                />
            )}
        </ConfirmDialog>
    )
}

