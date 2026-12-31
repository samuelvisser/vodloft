import {UseFormReturn} from 'react-hook-form'
import ReadMore from '../../utils/ReadMore'
import StreamAddressField from './StreamAddressField'
import StreamDeliveryFields from './StreamDeliveryFields'
import StreamSignInFields from './StreamSignInFields'
import type {RssStreamProfileRead} from '../../types/schemas/rss_stream_profile'

type Props = {
    form: UseFormReturn<any>
    isCreating?: boolean
    /** The saved feed, for its password. */
    saved?: RssStreamProfileRead
    onRegenerateToken?: () => void | Promise<void>
    regeneratingToken?: boolean
}

/** The feed's address with the user name and password in it, for apps that cannot ask for them. */
function withSignIn(feedUrl: string, username: string, password: string): string {
    try {
        const url = new URL(feedUrl)
        url.username = username
        url.password = password
        return url.toString()
    } catch {
        return feedUrl
    }
}

/** The settings of an RSS feed that do not depend on a Site, and the address a podcast app subscribes to. */
export default function RssStreamProfileForm({form, isCreating, saved, onRegenerateToken, regeneratingToken}: Props) {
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

            <StreamSignInFields
                form={form}
                idPrefix="rss"
                app="podcast app"
                saved={saved}
                help={(
                    <ReadMore summary={<span>Your podcast app signs in to the feed, so its address alone does not open it.</span>}>
                        <p>
                            Apps such as Overcast and AntennaPod ask for the user name and password when you add the
                            feed by its URL; Pocket Casts takes the URL with them in it. Others, such as Spotify,
                            cannot sign in at all.
                        </p>
                        <p>Episodes, pictures and chapters in the feed open by the secret in their own addresses.</p>
                    </ReadMore>
                )}
            />

            {!isCreating && saved?.requireSignIn && feedUrl && (
                <StreamAddressField
                    id="feed-url-with-sign-in"
                    label="Feed URL with sign-in"
                    what="feed URL with sign-in"
                    value={withSignIn(feedUrl, saved.signInUsername, saved.signInPassword)}
                    help="For apps that take the user name and password in the URL, such as Pocket Casts."
                />
            )}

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
                                This feed stays reachable even when local authentication is enabled for the VODLoft UI: your podcast app only signs in when the feed requires its user name and password. You can freely edit this text, for example to use a different hostname.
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
