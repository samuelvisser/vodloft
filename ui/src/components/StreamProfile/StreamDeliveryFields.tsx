import {ReactNode} from 'react'
import {UseFormReturn} from 'react-hook-form'
import NumberInput from '../common/NumberInput'

type Props = {
    form: UseFormReturn<any>
    maxItemsLabel: string
    maxItemsHelp: ReactNode
}

/** How many episodes a stream profile of any type offers. What it does per Site is in StreamSiteFields. */
export default function StreamDeliveryFields({form, maxItemsLabel, maxItemsHelp}: Props) {
    const {formState: {errors}, register} = form
    return (
        <div className="form-row">
            <label htmlFor="stream-max-items">{maxItemsLabel}</label>
            <NumberInput
                id="stream-max-items"
                inputMode="numeric"
                min={0}
                step={1}
                {...register('maxItems', {valueAsNumber: true})}
                aria-invalid={!!errors.maxItems}
                aria-describedby={errors.maxItems ? 'stream-max-items-error' : 'stream-max-items-help'}
            />
            {errors.maxItems && (
                <div id="stream-max-items-error" className="error" role="alert" aria-live="polite">
                    {String(errors.maxItems.message)}
                </div>
            )}
            <div className="help" id="stream-max-items-help">{maxItemsHelp}</div>
        </div>
    )
}
