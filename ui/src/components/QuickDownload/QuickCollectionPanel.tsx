import {useMemo} from 'react'
import SimpleSelect from '../common/SimpleSelect'
import {createSelectRegistry} from '../../utils/selectRegistry'
import {collectionCountLabel, collectionCounts} from '../../lib/quickDownloads'
import type {QuickCollection} from '../../types/schemas/quick_download'

function shortDate(value: Date | null | undefined): string | null {
    return value ? value.toLocaleDateString(undefined, {day: 'numeric', month: 'short', year: 'numeric'}) : null
}

/**
 * For a collection's link: how many of its videos to download, and a few of its newest ones. Its videos
 * arrive as one ZIP file.
 */
export default function QuickCollectionPanel({collection, count, onCountChange}: {
    collection: QuickCollection
    count: string
    onCountChange: (value: string) => void
}) {
    const registry = useMemo(() => {
        const counts = collectionCounts(collection)
        return createSelectRegistry(
            'QuickCollectionCount',
            Object.fromEntries(counts.map((value) => [value, {label: collectionCountLabel(collection, value)}])),
            counts,
        )
    }, [collection])
    const names = collection.mediaNames
    return (
        <div className="quick-collection">
            <div className="quick-collection-count">
                <label htmlFor="quick-collection-count">Download</label>
                <SimpleSelect inputId="quick-collection-count" registry={registry} value={count} onChange={onCountChange}/>
            </div>
            <p className="quick-muted quick-collection-note">
                {collection.inListOrder
                    ? `The ${names.plural} come in one ZIP file, numbered in the order of the list.`
                    : `The ${names.plural} come in one ZIP file. Each one is downloaded in the format you choose below.`}
                {collection.maxItems ? ` The rules in Settings allow up to ${collection.maxItems} at a time.` : ''}
            </p>
            {collection.examples.length > 0 && (
                <div className="quick-collection-examples">
                    <small className="quick-muted">{collection.inListOrder ? `First ${names.plural}` : `Newest ${names.plural}`}</small>
                    <ul>
                        {collection.examples.map((example, index) => (
                            <li key={index}>
                                <span className="quick-collection-example-title">{example.title}</span>
                                {example.publishedAt && <small className="quick-muted">{shortDate(example.publishedAt)}</small>}
                            </li>
                        ))}
                    </ul>
                </div>
            )}
        </div>
    )
}
