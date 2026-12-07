import {useMemo} from 'react'
import {Controller, type UseFormReturn, useWatch} from 'react-hook-form'

import {useCollections, useCreators} from '../../lib/queries'
import {createSelectRegistry} from '../../utils/selectRegistry'
import ReadMore from '../../utils/ReadMore'
import Select from '../common/Select'
import {FollowCheck} from './FollowsSettings'

const CREATOR = 'creator:'
const COLLECTION = 'collection:'

/**
 * Whether a Collection profile is only offered for the creators and collections the user chose. Off by default, when
 * it is offered for every collection its type and Sites fit.
 */
export default function LocalMediaProfileChosenField({form}: {form: UseFormReturn<any>}) {
    const {control, setValue, formState: {errors}} = form
    const [limited, creatorIds, collectionIds] = useWatch({
        control, name: ['limitedToChosen', 'creatorIds', 'collectionIds'],
    }) as [boolean | undefined, number[] | undefined, number[] | undefined]
    const {data: creators} = useCreators()
    const {data: collections} = useCollections()

    const creatorReg = useMemo(() => createSelectRegistry(
        'LocalMediaProfileCreators',
        Object.fromEntries((creators ?? []).map((creator) => [`${CREATOR}${creator.id}`, {label: creator.title}])),
        (creators ?? []).map((creator) => `${CREATOR}${creator.id}`),
    ), [creators])
    const collectionReg = useMemo(() => createSelectRegistry(
        'LocalMediaProfileCollections',
        Object.fromEntries((collections ?? []).map((collection) => [`${COLLECTION}${collection.id}`, {label: collection.title}])),
        (collections ?? []).map((collection) => `${COLLECTION}${collection.id}`),
    ), [collections])
    const groups = [
        ...(creatorReg.options.length ? [{label: 'Creators', options: creatorReg.options}] : []),
        ...(collectionReg.options.length ? [{label: 'Collections', options: collectionReg.options}] : []),
    ]
    const chosen = [
        ...(creatorIds ?? []).map((id) => `${CREATOR}${id}`),
        ...(collectionIds ?? []).map((id) => `${COLLECTION}${id}`),
    ]
    const error = errors.collectionIds ?? errors.creatorIds ?? errors.limitedToChosen

    return (
        <div className="form-row">
            <Controller
                control={control}
                name="limitedToChosen"
                render={({field}) => (
                    <FollowCheck
                        id="mp-limited-to-chosen"
                        checked={!!field.value}
                        following={false}
                        onChange={(checked) => field.onChange(checked)}
                        label="Only for chosen creators and collections"
                        description="Offer this profile only for the collections you choose here, and for every collection of the creators you choose."
                    />
                )}
            />
            {limited && (
                <div className="media-files-checks--indented">
                    <Select
                        inputId="mp-chosen"
                        aria-label="Creators and collections"
                        isMulti
                        isSearchable
                        isClearable
                        closeMenuOnSelect={false}
                        placeholder="Choose creators and collections"
                        options={groups}
                        value={[...creatorReg.options, ...collectionReg.options].filter((option) => chosen.includes(option.value))}
                        onChange={(options) => {
                            const picked = options.map((option) => option.value)
                            const ids = (prefix: string) => picked
                                .filter((value) => value.startsWith(prefix))
                                .map((value) => Number(value.slice(prefix.length)))
                            setValue('creatorIds', ids(CREATOR), {shouldDirty: true})
                            setValue('collectionIds', ids(COLLECTION), {shouldDirty: true, shouldValidate: true})
                        }}
                        aria-invalid={!!error}
                        aria-describedby={error ? 'mp-chosen-error' : 'mp-chosen-help'}
                    />
                    {error && (
                        <div id="mp-chosen-error" className="error" role="alert" aria-live="polite">
                            {String(error.message)}
                        </div>
                    )}
                    <div className="help" id="mp-chosen-help">
                        <ReadMore summary="A collection a creator gets later is offered this profile too.">
                            <p>
                                A collection that already uses this profile keeps it, and media already downloaded
                                with it stays where it is.
                            </p>
                        </ReadMore>
                    </div>
                </div>
            )}
        </div>
    )
}
