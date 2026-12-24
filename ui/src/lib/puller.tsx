import {reconcileOperationSnapshots} from './operationSnapshots'
import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useMemo,
  useSyncExternalStore,
} from 'react'
import {type QueryClient, useQuery} from '@tanstack/react-query'
import {
  FrontendPullReadSchema,
  FrontendPullVersionSchema,
  type FrontendPullData,
  type FrontendPullRead,
} from '../types/schemas/puller'
import {usePageActive} from './pageActivity'
import {VODLOFT_BUILD_ID as FRONTEND_BUILD_ID, VODLOFT_VERSION as FRONTEND_APP_VERSION} from 'virtual:vodloft-version'
import {apiUrl} from './api'


export const FRONTEND_PULLER_QUERY_KEY = ['frontendPuller'] as const
export const FRONTEND_PULLER_SLOW_MS = 5_000
export const FRONTEND_PULLER_FAST_MS = 1_250

const DEV_BACKEND_VERSION_KEY = 'vodloft.dev.backend-version'
// Once a newer VODLoft is seen, this page keeps saying so until it is loaded again.
let newVersionReady = false
const newVersionListeners = new Set<() => void>()

type FrontendPullerContextValue = {
  snapshot: FrontendPullRead | undefined
  data: FrontendPullData | undefined
  isLoading: boolean
  error: Error | null
  refetch: () => Promise<unknown>
}

type FrontendPullerProps = {
  children: ReactNode
  onUnauthorized?: () => void
}

class FrontendPullError extends Error {
  constructor(readonly status: number) {
    super('HTTP ' + status)
  }
}

const FrontendPullerContext = createContext<FrontendPullerContextValue | null>(null)

/** Whether the server runs another VODLoft than this page was built for. In development the running backend is
 * authoritative: only a change of its version since this tab first saw it counts. */
function frontendIsOutdated(backendAppVersion: string, backendBuildId: string): boolean {
  if (import.meta.env.DEV) {
    const previousBackendVersion = window.sessionStorage.getItem(DEV_BACKEND_VERSION_KEY)
    if (previousBackendVersion === null) {
      window.sessionStorage.setItem(DEV_BACKEND_VERSION_KEY, backendAppVersion)
      return false
    }
    if (previousBackendVersion === backendAppVersion) return false
    // The page loaded again after this runs the new version, so that one is the version it then compares with.
    window.sessionStorage.setItem(DEV_BACKEND_VERSION_KEY, backendAppVersion)
    return true
  }
  return backendAppVersion !== FRONTEND_APP_VERSION
    // A new build of the same version, such as a test build deployed again, has a build id of its own.
    || (!!backendBuildId && !!FRONTEND_BUILD_ID && backendBuildId !== FRONTEND_BUILD_ID)
}

function noteVersion(backendAppVersion: string, backendBuildId: string) {
  if (newVersionReady || !frontendIsOutdated(backendAppVersion, backendBuildId)) return
  newVersionReady = true
  newVersionListeners.forEach((listener) => listener())
}

function subscribeNewVersion(listener: () => void) {
  newVersionListeners.add(listener)
  return () => {
    newVersionListeners.delete(listener)
  }
}

/** Whether a newer VODLoft was deployed since this page was loaded. The page keeps running the one it has, so nothing
 * you are doing is lost; it offers to load the new one instead (``NewVersionNotice``). */
export function useNewVersion(): boolean {
  return useSyncExternalStore(subscribeNewVersion, () => newVersionReady)
}

async function fetchFrontendPuller(signal?: AbortSignal): Promise<FrontendPullRead> {
  const base = apiUrl()
  const response = await fetch(base + '/pull', {credentials: 'include', signal})
  if (!response.ok) throw new FrontendPullError(response.status)

  const payload: unknown = await response.json()
  const {appVersion, buildId} = FrontendPullVersionSchema.parse(payload)
  noteVersion(appVersion, buildId)
  return FrontendPullReadSchema.parse(payload)
}

export function refreshFrontendPuller(queryClient: QueryClient) {
  return queryClient.invalidateQueries({queryKey: FRONTEND_PULLER_QUERY_KEY})
}

export default function FrontendPuller({children, onUnauthorized}: FrontendPullerProps) {
  const pageActive = usePageActive()
  const query = useQuery({
    queryKey: FRONTEND_PULLER_QUERY_KEY,
    queryFn: ({signal}) => fetchFrontendPuller(signal),
    enabled: pageActive,
    structuralSharing: (previous, incoming) => reconcileOperationSnapshots(
      previous as FrontendPullRead | undefined, incoming as FrontendPullRead,
    ),
    staleTime: 0,
    retry: false,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
    refetchIntervalInBackground: false,
    refetchInterval: (current) => {
      if (current.state.error instanceof FrontendPullError && current.state.error.status === 401) {
        return false
      }
      return current.state.data?.mode === 'fast'
        ? FRONTEND_PULLER_FAST_MS
        : FRONTEND_PULLER_SLOW_MS
    },
  })

  useEffect(() => {
    if (query.error instanceof FrontendPullError && query.error.status === 401) {
      onUnauthorized?.()
    }
  }, [onUnauthorized, query.error])

  const value = useMemo<FrontendPullerContextValue>(() => ({
    snapshot: query.data,
    data: query.data?.data,
    isLoading: query.isLoading,
    error: query.error instanceof Error ? query.error : null,
    refetch: query.refetch,
  }), [query.data, query.error, query.isLoading, query.refetch])

  return (
    <FrontendPullerContext.Provider value={value}>
      {children}
    </FrontendPullerContext.Provider>
  )
}

export function useFrontendPuller() {
  const value = useContext(FrontendPullerContext)
  if (value === null) {
    throw new Error('useFrontendPuller must be used inside FrontendPuller')
  }
  return value
}
