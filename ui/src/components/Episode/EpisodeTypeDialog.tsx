import {useEffect, useId, useMemo} from 'react'
import {Controller, useForm} from 'react-hook-form'
import {zodResolver} from '@hookform/resolvers/zod'

import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import SimpleSelect from '../common/SimpleSelect'
import LoadingNote from '../common/LoadingNote'
import {ChangeChips, Steps} from '../common/ChangePreview/ChangeSteps'
import EffectSteps, {effectsDelete} from '../common/ChangePreview/EffectSteps'
import {faIcon} from '../../icons/faIcon'
import {apiUrl} from '../../lib/api'
import type {CollectionWords} from '../../lib/collectionWords'
import {usePreview} from '../../lib/usePreview'
import {buildServerAwareSubmit} from '../../utils/buildServerAwareSubmit'
import {createSelectRegistry} from '../../utils/selectRegistry'
import {
    episodeTypeFormSchema, type EpisodeTypeForm, EpisodeTypePreviewSchema, type EpisodeTypes, EpisodeTypesSchema,
} from '../../types/schemas/episode_type'
import '../common/ChangePreview/ChangePreview.css'
import './EpisodeTypeDialog.css'

type Props = {
    open: boolean
    episodeSlug: string
    types: EpisodeTypes
    /** What its Site is called, which the type it gives is named after. */
    siteName: string
    /** The other seasons the same video is in, whose episodes get the same type. */
    otherSeasons: string[]
    words: CollectionWords
    onDismiss: () => void
    onSaved: (saved: EpisodeTypes) => void
}

/** Gives an episode another type by hand when its Site got it wrong, or its Site's again, after showing what that
 * does to its number, its files and what the Download Profiles download. */
export default function EpisodeTypeDialog({open, episodeSlug, types, siteName, otherSeasons, words, onDismiss, onSaved}: Props) {
    const fieldId = useId()
    const form = useForm<EpisodeTypeForm>({
        resolver: zodResolver(episodeTypeFormSchema),
        // The type the episode has now: it changes from episode to episode, so it is no Zod default.
        defaultValues: {tag: types.tag},
    })
    const {control, reset, watch, formState: {errors, isSubmitting}} = form

    useEffect(() => {
        if (open) reset({tag: types.tag})
    }, [open, types.tag, reset])

    const tag = watch('tag')
    const registry = useMemo(() => createSelectRegistry(
        'EpisodeType',
        Object.fromEntries(types.choices.map((choice) => [choice.key, {
            label: choice.key === types.siteTag ? `${choice.label} (as on ${siteName})` : choice.label,
            help: choice.help,
        }])),
        types.choices.map((choice) => choice.key),
    ), [types.choices, types.siteTag, siteName])
    const label = (key: string) => types.choices.find((choice) => choice.key === key)?.label ?? key
    const picked = types.choices.find((choice) => choice.key === tag)
    const changes = open && !!tag && tag !== types.tag
    // Picking the Site's type again only stops following the choice: the episode may keep its number.
    const backToSite = open && types.chosen && tag === types.siteTag && tag === types.tag

    const {data: preview, isLoading, isError, refetch} = usePreview({
        key: ['episode', episodeSlug, 'typePreview'],
        draft: changes ? tag : null,
        settleMs: 0,
        request: (draft, signal) => fetch(
            `${apiUrl()}/episodes/${encodeURIComponent(episodeSlug)}/type/preview?tag=${encodeURIComponent(draft)}`,
            {signal, credentials: 'include'},
        ),
        schema: EpisodeTypePreviewSchema,
        failure: 'Could not look up what the change does',
        busy: (found) => !!found.busy,
    })
    const current = changes && preview?.tag === tag ? preview : undefined

    const save = buildServerAwareSubmit<EpisodeTypeForm, EpisodeTypeForm, EpisodeTypes>(form, async (values) => fetch(
        `${apiUrl()}/episodes/${encodeURIComponent(episodeSlug)}/type`,
        {
            method: 'PUT', credentials: 'include', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({tag: values.tag, fingerprint: current?.fingerprint ?? null}),
        },
    ), {
        parseSuccess: async (response) => EpisodeTypesSchema.parse(await response.json()),
        fallbackField: 'tag',
        genericMessage: `Could not change the type of this ${words.episode.singular}`,
        onSuccess: (saved) => {
            onSaved(saved)
            onDismiss()
        },
    })

    const confirm = async () => {
        await save()
        // A refused save, such as when what the change does changed since the user looked, shows the change again.
        if (changes) await refetch()
    }

    const deletes = !!current && effectsDelete(current.effects)
    const ready = backToSite || (!!current && !current.busy && !current.refusal)

    return (
        <ConfirmDialog
            open={open}
            title={`Change the type of this ${words.episode.singular}`}
            onDismiss={onDismiss}
            icon={faIcon('fass', 'tag')}
            iconTone={deletes ? 'danger' : 'default'}
            className="change-preview episode-type-dialog"
            confirmButton={{
                label: 'Change type',
                onClick: confirm,
                className: deletes ? 'btn btn-danger' : 'btn btn-primary',
                disabled: !ready || isSubmitting,
            }}
        >
            <div className="form-field episode-type-field">
                <label htmlFor={fieldId}>Type</label>
                <Controller
                    control={control}
                    name="tag"
                    render={({field}) => (
                        <SimpleSelect
                            inputId={fieldId}
                            registry={registry}
                            value={field.value}
                            onChange={field.onChange}
                            aria-invalid={!!errors.tag}
                        />
                    )}
                />
                {picked && <p className="help">{picked.help}</p>}
                {errors.tag?.message && <p className="error" role="alert">{errors.tag.message}</p>}
            </div>
            {otherSeasons.length > 0 && (
                <p className="help">
                    The same video in {otherSeasons.join(', ')} gets this type too.
                </p>
            )}
            {backToSite && <p>This {words.episode.singular} follows {siteName} again, and keeps its number.</p>}
            {changes && isLoading && <LoadingNote>Looking at what changes…</LoadingNote>}
            {changes && isError && <p className="error" role="alert">VODLoft could not look up what the change does.</p>}
            {current && (
                <>
                    <ChangeChips before={label(types.tag)} after={label(tag)}/>
                    {current.refusal
                        ? <p className="error" role="alert">{current.refusal}</p>
                        : (
                            <Steps>
                                <EffectSteps effects={current.effects} words={words}/>
                            </Steps>
                        )}
                    {current.busy && <p className="error" role="alert">{current.busy.text}</p>}
                </>
            )}
        </ConfirmDialog>
    )
}
