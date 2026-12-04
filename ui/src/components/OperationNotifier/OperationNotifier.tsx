import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useMemo,
  useRef,
} from 'react'
import {useQueryClient} from '@tanstack/react-query'
import {toast} from '../../lib/toast'
import {type TaskOperationRead} from '../../types/schemas/operation'
import {invalidateForOperations} from '../../lib/operationInvalidation'
import {useFrontendPuller} from '../../lib/puller'
import {type OperationNotificationDefinitions} from './OperationNotificationDefinitions'

const ACTIVE_STATUSES = new Set(['QUEUED', 'RUNNING', 'WAITING'])
const TERMINAL_STATUSES = new Set(['SUCCEEDED', 'PARTIAL', 'FAILED', 'CANCELED'])

type OperationContextValue = {
  operations: TaskOperationRead[]
  findActive: (
    kind: string,
    resourceType?: string,
    resourceId?: number | null,
  ) => TaskOperationRead | undefined
}

const OperationContext = createContext<OperationContextValue>({
  operations: [],
  findActive: () => undefined,
})

export default function OperationNotifier({
  children,
  definitions,
}: {
  children: ReactNode
  definitions: OperationNotificationDefinitions
}) {
  const queryClient = useQueryClient()
  const handledRef = useRef(new Set<string>())
  const previousActiveRef = useRef(new Map<string, TaskOperationRead>())
  const {data: pullData} = useFrontendPuller()
  const operations = pullData?.operations ?? []

  // An operation that finished long ago leaves the pull before this page saw it
  // end. Remembering the active snapshot still lets this page refresh the
  // affected ordinary queries.
  useEffect(() => {
    if (!pullData) return

    const currentById = new Map(operations.map((operation) => [operation.id, operation]))
    const currentActive = new Map(
      operations
        .filter((operation) => ACTIVE_STATUSES.has(operation.status))
        .map((operation) => [operation.id, operation]),
    )

    const vanished = [...previousActiveRef.current]
      .filter(([operationId]) => !currentActive.has(operationId) && !currentById.has(operationId))
      .map(([, previous]) => previous)
    void invalidateForOperations(queryClient, vanished)
    previousActiveRef.current = currentActive
  }, [operations, pullData, queryClient])

  // A finished operation's domain-data refresh runs in every browser that sees it. How it ended reaches whoever
  // started it as a toast of theirs, from the backend (see Toasts).
  useEffect(() => {
    // Toasts that finished operations made obsolete, such as the offer of a
    // file that has since been downloaded here, in another tab or on another
    // device.
    for (const operation of operations) {
      if (operation.status !== 'SUCCEEDED') continue
      const toastId = definitions[operation.kind]?.dismissesToast?.(operation)
      if (toastId) toast.dismiss(toastId)
    }

    const finished = operations.filter((operation) => (
      TERMINAL_STATUSES.has(operation.status) && !handledRef.current.has(operation.id)
    ))
    if (finished.length === 0) return
    for (const operation of finished) handledRef.current.add(operation.id)
    void invalidateForOperations(queryClient, finished)
  }, [definitions, operations, queryClient])

  const value = useMemo<OperationContextValue>(() => ({
    operations,
    findActive: (kind, resourceType, resourceId) => operations.find((operation) => (
      ACTIVE_STATUSES.has(operation.status)
      && operation.kind === kind
      && (resourceType === undefined || operation.resourceType === resourceType)
      && (resourceId === undefined || operation.resourceId === resourceId)
    )),
  }), [operations])

  return (
    <OperationContext.Provider value={value}>
      {children}
    </OperationContext.Provider>
  )
}

export function useOperations() {
  return useContext(OperationContext)
}

export function useActiveOperation(
  kind: string,
  resourceType?: string,
  resourceId?: number | null,
) {
  const {findActive} = useOperations()
  if (resourceId === null) return undefined
  return findActive(kind, resourceType, resourceId)
}
