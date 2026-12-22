import {Link} from 'react-router-dom'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'

import {can} from '../../lib/access'
import {useSiteAuthentication, useSourceApi, useSources} from '../../lib/queries'
import {faIcon} from '../../icons/faIcon'
import './ApiKeyNote.css'

/** Where a Site's API key is set: its row under Settings › Sites › Authentication, opened. */
export function apiKeySettingsLink(siteKey: string): string {
    return `/settings?${new URLSearchParams({tab: 'sources', site: siteKey}).toString()}`
}

/** A small note under a collection's indexing, while its Site would index much quicker with a free API key that
 *  VODLoft has not got, such as YouTube without a YouTube Data API key. Only for those who can set the key. */
export default function ApiKeyIndexingNote({siteKey}: {siteKey: string}) {
    const allowed = can('sources', 'manage')
    const {data: sites} = useSiteAuthentication(allowed)
    const site = sites?.find((candidate) => candidate.key === siteKey)
    const sourceKey = site?.apiKeySourceKey ?? null
    const {data: status} = useSourceApi(sourceKey ?? '', allowed && sourceKey !== null)
    const {data: sources} = useSources()
    if (!site || sourceKey === null || !status || status.keyHint) return null
    const source = sources?.find((candidate) => candidate.id === sourceKey)
    return (
        <p className="api-key-indexing-note" role="note">
            <FontAwesomeIcon icon={faIcon('fass', 'key')} className="api-key-indexing-note-icon" aria-hidden="true"/>
            <span>
                Indexing {site.name}{source ? ` through ${source.name}` : ''} is slow. To speed it up,{' '}
                <Link to={apiKeySettingsLink(site.key)}>add a free {site.name} API key</Link>.
            </span>
        </p>
    )
}
