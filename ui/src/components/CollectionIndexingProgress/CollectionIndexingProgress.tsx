import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {faIcon} from '../../icons/faIcon'

import {useActiveOperation} from '../OperationNotifier/OperationNotifier'
import ProgressBar from '../common/ProgressBar'
import {presentIndexingLabel, presentScanningLabel} from '../../lib/operationProgress'
import type {Noun} from '../../lib/collectionWords'
import './CollectionIndexingProgress.css'

type Props = {
    collectionId: number
    className?: string
    /** What the collection calls its episodes: tracks in a Music collection. */
    episode?: Noun
}

export default function CollectionIndexingProgress({collectionId, className, episode}: Props) {
    const indexingOperation = useActiveOperation('collection.index', 'collection', collectionId)
    // Sync now scans the Collection again; it gets the same banner while it runs.
    const scanningOperation = useActiveOperation('collection.sync', 'collection', collectionId)
    const operation = indexingOperation ?? scanningOperation

    if (!operation) return null

    const progress = typeof operation.progress === 'number' && operation.progress > 0
        ? operation.progress
        : null
    const classes = ['collection-indexing-progress', className].filter(Boolean).join(' ')

    return (
        <div className={classes} aria-live="polite">
            <div className="collection-indexing-label">
                <span>
                    {indexingOperation ? presentIndexingLabel(indexingOperation, episode) : presentScanningLabel(operation, episode)}
                </span>
                {progress == null && <FontAwesomeIcon icon={faIcon('fass', 'spinner')} spin aria-hidden="true"/>}
            </div>
            {progress != null && <ProgressBar value={progress} ariaLabel={indexingOperation ? 'Indexing progress' : 'Scanning progress'}/>}
        </div>
    )
}
