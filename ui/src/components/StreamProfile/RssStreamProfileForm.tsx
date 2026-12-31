import {UseFormReturn} from 'react-hook-form'
import ReadMore from '../../utils/ReadMore'
import StreamAddressField from './StreamAddressField'
import StreamDeliveryFields from './StreamDeliveryFields'

type Props = {
    form: UseFormReturn<any>
    isCreating?: boolean
    onRegenerateToken?: () => void | Promise<void>
    regeneratingToken?: boolean
}

/** The settings of an RSS feed that do not depend on a Site, and the address a podcast app subscribes to. */
export default function RssStreamProfileForm({form, isCreating, onRegenerateToken, regeneratingToken}: Props) {
    const {formState: {errors}, register, watch} = form
    const feedUrl: string | undefined = watch('feedUrl')

    return (
        <>
            <StreamDeliveryFields
                form={form}
                maxItemsLabel="Maximum episodes in RSS feed"
                maxItemsHelp={(
                    <ReadMore summary={<span>Include only the newest episodes. Keeping this low speeds up RSS experience.</span>}>
                        <p>
                            Capping the amount of included episodes usually greatly improves the performance of your RSS feed.
                        </p>
                        <p>
                            Set to 0 to remove all limits.
                        </p>
                    </ReadMore>
                )}
            />

            {!isCreating && (
                <StreamAddressField
                    id="feed-url"
                    label="RSS feed URL"
                    what="RSS feed URL"
                    value={feedUrl}
                    inputProps={{placeholder: 'https://example.com/feed.xml', ...register('feedUrl')}}
                    onRegenerate={onRegenerateToken}
                    regenerating={regeneratingToken}
                    error={errors.feedUrl ? String(errors.feedUrl.message) : undefined}
                    help={(
                        <ReadMore summary={<span>Paste this URL into your podcast app.</span>}>
                            <p>
                                This feed stays reachable even when local authentication is enabled for the VODLoft UI, so your podcast app never needs to log in. You can freely edit this text, for example to use a different hostname.
                            </p>
                            <p>
                                If this URL ever leaks, use <strong>Regenerate</strong> to mint a new one and immediately invalidate the old one.
                            </p>
                        </ReadMore>
                    )}
                />
            )}
        </>
    )
}
