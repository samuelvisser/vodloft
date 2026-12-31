import {faIcon} from '../../icons/faIcon'
import {useOperations} from '../OperationNotifier/OperationNotifier'
import PageBanner from '../PageBanner/PageBanner'


const ACTIVE_STATUSES = new Set(['QUEUED', 'RUNNING', 'WAITING'])


export default function BackgroundMigrationBanner() {
  const {operations} = useOperations()
  const operation = operations.find((candidate) => (
    candidate.kind === 'system.background_migrations'
    && ACTIVE_STATUSES.has(candidate.status)
  ))

  if (!operation) return null

  const progress = operation.progress ?? 0

  return (
    <PageBanner icon={faIcon('fass', 'database')} tone="warning">
      <strong>
        Background migration in progress
        {progress > 0 ? ` — ${progress}%` : ''}
      </strong>
      {' '}A background migration is currently running. Other scheduled work is temporarily paused.
      Please keep VODLoft running while the migration is in progress.
      {operation.message && operation.message !== 'Running' && (
        <span className="page-banner-detail">{operation.message}</span>
      )}
    </PageBanner>
  )
}
