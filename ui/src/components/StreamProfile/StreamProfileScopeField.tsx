import {Controller, type UseFormReturn, useWatch} from 'react-hook-form'
import ReadMore from '../../utils/ReadMore'
import Select from '../common/Select'
import SimpleSelect from '../common/SimpleSelect'
import {useCollections, useStreamScopeSites} from '../../lib/queries'
import {useCollectionSelectRegistry} from '../../types/collection'
import {createSelectRegistry} from '../../utils/selectRegistry'
import {type StreamProfileScope, StreamProfileScopeReg} from '../../types/schemas/stream_profile_fields'
import type {StreamProfileMode} from './StreamProfileForm'

/** What a profile of several collections makes of each one, in the words of its type. */
const EACH: Record<StreamProfileMode, string> = {
    rss: 'Their episodes come together in one feed, newest first.',
    iptv: 'Each collection becomes a channel of its own, numbered on from the channel number.',
    webdav: 'Each collection becomes a show folder of its own in the share.',
    base: 'Their episodes come together, newest first.',
}

type Props = {
    form: UseFormReturn<any>
    mode: StreamProfileMode
}

/** Which collections a stream profile covers: one, the ones the user picks, every one, or everything from a Site. */
export default function StreamProfileScopeField({form, mode}: Props) {
    const {control, formState: {errors}, setValue} = form
    const scope = useWatch({control, name: 'scope'}) as StreamProfileScope
    const collectionIds = (useWatch({control, name: 'collectionIds'}) ?? []) as number[]
    const {data: collections} = useCollections()
    const collectionReg = useCollectionSelectRegistry(collections)
    const {data: sites} = useStreamScopeSites(scope === 'site')
    const siteReg = createSelectRegistry(
        'StreamScopeSite',
        Object.fromEntries((sites ?? []).map((site) => [site.key, {label: site.name}])),
        (sites ?? []).map((site) => site.key),
    )

    const changeScope = (next: StreamProfileScope) => {
        setValue('scope', next, {shouldDirty: true})
        // One collection keeps the first of the chosen ones, and chosen ones start from the one.
        if (next === 'collection') setValue('collectionIds', collectionIds.slice(0, 1), {shouldDirty: true})
        if (next === 'all' || next === 'site') setValue('collectionIds', [], {shouldDirty: true})
        if (next !== 'site') setValue('siteKey', null, {shouldDirty: true})
        // Seasons belong to one collection.
        if (next !== 'collection') {
            const filters = (form.getValues('filters') ?? []) as {field: string}[]
            if (filters.some((filter) => filter.field === 'seasons')) {
                setValue('filters', filters.filter((filter) => filter.field !== 'seasons'), {shouldDirty: true})
            }
        }
        void form.trigger(['collectionIds', 'siteKey'])
    }

    return (
        <>
            <div className="form-row">
                <label htmlFor="stream-profile-scope">Covers</label>
                <SimpleSelect
                    inputId="stream-profile-scope"
                    registry={StreamProfileScopeReg}
                    value={scope}
                    onChange={(value) => changeScope(value as StreamProfileScope)}
                    aria-describedby="stream-profile-scope-help"
                />
                <div className="help" id="stream-profile-scope-help">
                    <ReadMore summary={<span>Which collections the profile streams.</span>}>
                        <p>
                            Every collection is every collection in your library, also the ones you add later. Everything
                            from a Site is every episode on that Site, also in custom collections that hold links of
                            several Sites.
                        </p>
                        <p>{EACH[mode]}</p>
                    </ReadMore>
                </div>
            </div>

            {scope === 'collection' || scope === 'collections' ? (
                <div className="form-row">
                    <label htmlFor="stream-profile-collections">{scope === 'collection' ? 'Collection' : 'Collections'}</label>
                    <Controller
                        control={control}
                        name="collectionIds"
                        render={({field}) => {
                            const chosen = (field.value ?? []) as number[]
                            const common = {
                                inputId: 'stream-profile-collections',
                                onBlur: field.onBlur,
                                isDisabled: collectionReg.options.length === 0,
                                placeholder: collectionReg.options.length === 0 ? 'No collections found' : undefined,
                                'aria-invalid': !!errors.collectionIds,
                                'aria-describedby': errors.collectionIds ? 'stream-profile-collections-error' : undefined,
                            }
                            return scope === 'collection' ? (
                                <Select
                                    {...common}
                                    options={collectionReg.options}
                                    value={collectionReg.options.find((option) => Number(option.value) === chosen[0]) ?? null}
                                    onChange={(option) => field.onChange(option ? [Number(option.value)] : [])}
                                    isClearable
                                />
                            ) : (
                                <Select
                                    {...common}
                                    isMulti
                                    closeMenuOnSelect={false}
                                    options={collectionReg.options}
                                    value={collectionReg.options.filter((option) => chosen.includes(Number(option.value)))}
                                    onChange={(options) => field.onChange(options.map((option) => Number(option.value)))}
                                />
                            )
                        }}
                    />
                    {errors.collectionIds && (
                        <div id="stream-profile-collections-error" className="error" role="alert" aria-live="polite">
                            {String(errors.collectionIds.message)}
                        </div>
                    )}
                </div>
            ) : null}

            {scope === 'site' ? (
                <div className="form-row">
                    <label htmlFor="stream-profile-site">Site</label>
                    <Controller
                        control={control}
                        name="siteKey"
                        render={({field}) => (
                            <SimpleSelect
                                inputId="stream-profile-site"
                                registry={siteReg}
                                value={field.value ?? null}
                                onChange={(value) => field.onChange(value)}
                                onBlur={field.onBlur}
                                isDisabled={siteReg.options.length === 0}
                                placeholder={sites && siteReg.options.length === 0 ? 'No Sites with episodes yet' : undefined}
                                aria-invalid={!!errors.siteKey}
                                aria-describedby={errors.siteKey ? 'stream-profile-site-error' : undefined}
                            />
                        )}
                    />
                    {errors.siteKey && (
                        <div id="stream-profile-site-error" className="error" role="alert" aria-live="polite">
                            {String(errors.siteKey.message)}
                        </div>
                    )}
                </div>
            ) : null}
        </>
    )
}
