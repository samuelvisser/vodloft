import {partialMatchKey, type QueryClient, type QueryKey} from '@tanstack/react-query'

import {type TaskOperationRead} from '../types/schemas/operation'
import {removeEpisodePreviewFromStorage, removeSeasonsFromStorage} from './cache'
import {episodeQueryKeys} from './collectionQueryOptions'
import {quickDownloadToastId} from './quickDownloads'

/** How an operation someone started ended is told by the backend, as a toast of theirs. */
export type OperationNotificationDefinition = {
  label: string
  /** The toast this operation makes obsolete, such as the offer of a file that has now been downloaded. */
  dismissesToast?: (operation: TaskOperationRead) => string | undefined
}

export type OperationNotificationDefinitions = Readonly<
  Record<string, OperationNotificationDefinition>
>

/** The query keys an operation's outcome makes stale; each matches its key and every longer one. */
type InvalidationCollector = QueryKey[]
type OperationInvalidation = (
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) => void

export type FrontendOperationDefinition = OperationNotificationDefinition & {
  kind: string
  resourceType: string
  invalidate?: OperationInvalidation
}

function contextString(operation: TaskOperationRead, key: string): string | undefined {
  const value = operation.context?.[key]
  return typeof value === 'string' && value ? value : undefined
}

function resultString(operation: TaskOperationRead, key: string): string | undefined {
  const value = operation.result?.data?.[key]
  return typeof value === 'string' && value ? value : undefined
}

function invalidateCollectionEpisodeQueries(
  collectionSlug: string,
  invalidations: InvalidationCollector,
) {
  removeEpisodePreviewFromStorage(collectionSlug)
  invalidations.push(
    episodeQueryKeys.forCollection(collectionSlug),
  )
}

function invalidateCollectionEpisodeData(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  const collectionSlug = contextString(operation, 'collection_slug')
  invalidations.push(
    ['collections'],
    ['collectionsView'],
  )
  if (collectionSlug) {
    invalidations.push(['collection', collectionSlug])
    invalidateCollectionEpisodeQueries(collectionSlug, invalidations)
  }
}

function invalidateCollectionStructure(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidateCollectionEpisodeData(operation, invalidations)
  invalidations.push(
    ['recentlyIndexedEpisodes'],
  )
  const collectionSlug = contextString(operation, 'collection_slug')
  if (!collectionSlug) return

  removeSeasonsFromStorage(collectionSlug)
  invalidations.push(
    ['seasons', collectionSlug],
    // The Seasons dialog, where a link gets its season once its videos are listed.
    ['collection', collectionSlug, 'seasonSettings'],
  )
}

function invalidateCollectionFiles(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  const collectionSlug = contextString(operation, 'collection_slug')
  invalidations.push(
    ['mediaDownloads'],
    ['mediaDownloadsView'],
  )
  if (collectionSlug) {
    invalidations.push(['collectionDownloads', collectionSlug])
  }
}

function invalidateCollectionDownloadDeletion(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidateCollectionFiles(operation, invalidations)
  invalidations.push(['downloadProfilesView'])
}

function invalidateEpisode(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  const episodeSlug = contextString(operation, 'episode_slug')
  const resultEpisodeSlug = resultString(operation, 'episode_slug')
  const collectionSlug = contextString(operation, 'collection_slug')
  if (episodeSlug) {
    invalidations.push(['episode', episodeSlug])
  }
  if (resultEpisodeSlug && resultEpisodeSlug !== episodeSlug) {
    invalidations.push(['episode', resultEpisodeSlug])
  }
  if (collectionSlug) {
    invalidateCollectionEpisodeQueries(collectionSlug, invalidations)
  }
}

function invalidateMovie(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  const movieSlug = contextString(operation, 'movie_slug')
  invalidations.push(['movies'])
  if (movieSlug) {
    invalidations.push(
      ['dailywireMovie', movieSlug],
    )
  }
}

function invalidateMovieFiles(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidateMovie(operation, invalidations)
  const movieSlug = contextString(operation, 'movie_slug')
  invalidations.push(
    ['mediaDownloads'],
    ['mediaDownloadsView'],
  )
  if (movieSlug) {
    invalidations.push(['movieDownloads', movieSlug])
  }
}

function invalidateLocalMediaProfileFiles(
  _operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidations.push(
    ['mediaDownloads'],
    ['mediaDownloadsView'],
    ['episodeDownloads'],
    ['movieDownloads'],
    ['collectionDownloads'],
    ['localMediaProfiles'],
    ['localMediaProfile'],
    ['localMediaProfileView'],
  )
}

function invalidateLocalMediaProfileDownloadDeletion(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidateLocalMediaProfileFiles(operation, invalidations)
  invalidations.push(
    ['downloadProfilesView'],
    ['downloadProfilesByCollectionSlug'],
  )
}

function invalidateDownloadProfileOutOfScope(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidateLocalMediaProfileDownloadDeletion(operation, invalidations)
  invalidations.push(
    ['downloadProfileView'],
    ['downloadProfileStatistics'],
    ['downloadProfileOutOfScope'],
  )
}

function invalidateMediaDownload(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  const episodeSlug = contextString(operation, 'episode_slug')
  const collectionSlug = contextString(operation, 'collection_slug')
  const movieSlug = contextString(operation, 'movie_slug')

  invalidations.push(
    ['mediaDownloads'],
    ['mediaDownloadsView'],
  )
  if (operation.resourceId != null) {
    invalidations.push(
      ['mediaDownloadHistory', operation.resourceId],
    )
  }
  if (episodeSlug) {
    invalidations.push(
      ['episodeDownloads', episodeSlug],
    )
  }
  if (collectionSlug) {
    invalidations.push(
      ['collectionDownloads', collectionSlug],
    )
  }
  if (movieSlug) {
    invalidations.push(
      ['movieDownloads', movieSlug],
      ['movies'],
    )
  }
}

function invalidateQuickDownloads(
  _operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidations.push(['quickDownloads'])
}

function quickDownloadId(operation: TaskOperationRead): string | undefined {
  return resultString(operation, 'quick_download_id') ?? contextString(operation, 'quick_download_id')
}

/** A file that went out, from wherever it was downloaded, no longer needs its offer. */
function quickDownloadDeliveredToast(operation: TaskOperationRead): string | undefined {
  const quickId = quickDownloadId(operation)
  return quickId ? quickDownloadToastId(quickId) : undefined
}

function invalidateMediaDownloadCollection(
  _operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidations.push(
    ['mediaDownloads'],
    ['mediaDownloadsView'],
    ['episodeDownloads'],
    ['movieDownloads'],
    ['collectionDownloads'],
    ['movies'],
  )
}

function invalidateTaskLedgerDefinition(
  definitionKey: string,
  invalidations: InvalidationCollector,
) {
  invalidations.push(
    ['taskLedger', definitionKey],
    ['taskLedger', 'list', definitionKey],
  )
}

function invalidateEpisodeCronJob(
  _operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidations.push(
    ['collections'],
    ['collectionsView'],
    ['episodes'],
    ['recentlyIndexedEpisodes'],
  )
}

function invalidateDownloadCronJob(
  _operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidations.push(
    ['mediaDownloads'],
    ['mediaDownloadsView'],
  )
}

function invalidateFindEpisodesCron(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidateEpisodeCronJob(operation, invalidations)
  invalidateTaskLedgerDefinition('fetch_new_episodes', invalidations)
}

function invalidateQuickCheckCron(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidateEpisodeCronJob(operation, invalidations)
  invalidateTaskLedgerDefinition('quick_check_new_videos', invalidations)
}

function invalidateFullRescanCron(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidateEpisodeCronJob(operation, invalidations)
  invalidateTaskLedgerDefinition('rescan_quick_checked_collections', invalidations)
}

function invalidateVerifyDownloadsCron(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidateDownloadCronJob(operation, invalidations)
  invalidateTaskLedgerDefinition('download_profile_worker', invalidations)
}

function invalidateFileWatcherCron(
  operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidateDownloadCronJob(operation, invalidations)
  invalidateTaskLedgerDefinition('file_watcher', invalidations)
}

function invalidateCollectionHealthCron(
  _operation: TaskOperationRead,
  invalidations: InvalidationCollector,
) {
  invalidations.push(
    ['attention'],
    ['collections'],
    ['collectionsView'],
  )
  invalidateTaskLedgerDefinition('check_collection_health', invalidations)
}

export const frontendOperationDefinitions = {
  'system.cron.find_episodes': {
    kind: 'system.cron.find_episodes',
    resourceType: 'system',
    label: 'Find new episodes',
    invalidate: invalidateFindEpisodesCron,
  },
  'system.cron.quick_check': {
    kind: 'system.cron.quick_check',
    resourceType: 'system',
    label: 'Quick check for new videos',
    invalidate: invalidateQuickCheckCron,
  },
  'system.cron.full_rescan': {
    kind: 'system.cron.full_rescan',
    resourceType: 'system',
    label: 'Re-scan collections with quick checks',
    invalidate: invalidateFullRescanCron,
  },
  'system.cron.verify_downloads': {
    kind: 'system.cron.verify_downloads',
    resourceType: 'system',
    label: 'Verify downloads',
    invalidate: invalidateVerifyDownloadsCron,
  },
  'system.cron.file_watcher': {
    kind: 'system.cron.file_watcher',
    resourceType: 'system',
    label: 'File watcher',
    invalidate: invalidateFileWatcherCron,
  },
  'system.cron.collection_health': {
    kind: 'system.cron.collection_health',
    resourceType: 'system',
    label: 'Check collection health',
    invalidate: invalidateCollectionHealthCron,
  },
  'collection.index': {
    kind: 'collection.index',
    resourceType: 'collection',
    label: 'Collection indexing',
    invalidate: invalidateCollectionStructure,
  },
  'collection.sync': {
    kind: 'collection.sync',
    resourceType: 'collection',
    label: 'Sync',
    invalidate: invalidateCollectionStructure,
  },
  'collection.refresh_metadata': {
    kind: 'collection.refresh_metadata',
    resourceType: 'collection',
    label: 'Info refresh',
    // It also writes what it finds into the downloaded files.
    invalidate: (operation, invalidations) => {
      invalidateCollectionEpisodeData(operation, invalidations)
      invalidateCollectionFiles(operation, invalidations)
    },
  },
  'episode.refresh_metadata': {
    kind: 'episode.refresh_metadata',
    resourceType: 'episode',
    label: 'Info refresh',
    invalidate: invalidateEpisode,
  },
  'collection.rename_files': {
    kind: 'collection.rename_files',
    resourceType: 'collection',
    label: 'File Rename',
    invalidate: invalidateCollectionFiles,
  },
  'collection.change_identification': {
    kind: 'collection.change_identification',
    resourceType: 'collection',
    label: 'Episode identification change',
    invalidate: (operation, invalidations) => {
      invalidateCollectionStructure(operation, invalidations)
      invalidateCollectionFiles(operation, invalidations)
    },
  },
  'collection.renumber': {
    kind: 'collection.renumber',
    resourceType: 'collection',
    label: 'Numbering again',
    invalidate: (operation, invalidations) => {
      invalidateCollectionStructure(operation, invalidations)
      invalidateCollectionFiles(operation, invalidations)
    },
  },
  'collection.remove_left_episodes': {
    kind: 'collection.remove_left_episodes',
    resourceType: 'collection',
    label: 'Removing what left',
    invalidate: (operation, invalidations) => {
      invalidateCollectionStructure(operation, invalidations)
      invalidateCollectionFiles(operation, invalidations)
    },
  },
  'collection.join_creator': {
    kind: 'collection.join_creator',
    resourceType: 'collection',
    label: 'Adding to a creator',
    invalidate: (operation, invalidations) => {
      invalidateCollectionEpisodeData(operation, invalidations)
      invalidations.push(['creators'], ['creator'])
    },
  },
  'collection.scan_existing_files': {
    kind: 'collection.scan_existing_files',
    resourceType: 'collection',
    label: 'Existing files scan',
    invalidate: (operation, invalidations) => {
      const collectionSlug = contextString(operation, 'collection_slug')
      invalidations.push(
        ['existingFiles', collectionSlug],
        ['existingFilesScans', collectionSlug],
      )
    },
  },
  'local_media_profile.manage_custom_indexes': {
    kind: 'local_media_profile.manage_custom_indexes',
    resourceType: 'local_media_profile',
    label: 'Custom indexing',
    invalidate: invalidateLocalMediaProfileFiles,
  },
  'local_media_profile.rename_files': {
    kind: 'local_media_profile.rename_files',
    resourceType: 'local_media_profile',
    label: 'File Rename',
    invalidate: invalidateLocalMediaProfileFiles,
  },
  'local_media_profile.move_episodes': {
    kind: 'local_media_profile.move_episodes',
    resourceType: 'local_media_profile',
    label: 'Move episodes',
    invalidate: (operation, invalidations) => {
      invalidateLocalMediaProfileFiles(operation, invalidations)
      invalidations.push(
        ['localMediaProfileMovePreview'],
        ['downloadProfilesView'],
        ['localMediaProfilesView'],
      )
    },
  },
  'local_media_profile.redownload_media': {
    kind: 'local_media_profile.redownload_media',
    resourceType: 'local_media_profile',
    label: 'Re-download media',
    invalidate: invalidateLocalMediaProfileFiles,
  },
  'local_media_profile.delete_downloads': {
    kind: 'local_media_profile.delete_downloads',
    resourceType: 'local_media_profile',
    label: 'Delete downloads',
    invalidate: invalidateLocalMediaProfileDownloadDeletion,
  },
  'download_profile.delete_out_of_scope': {
    kind: 'download_profile.delete_out_of_scope',
    resourceType: 'download_profile',
    label: 'Delete downloads outside its filters',
    invalidate: invalidateDownloadProfileOutOfScope,
  },
  'collection.delete_downloads': {
    kind: 'collection.delete_downloads',
    resourceType: 'collection',
    label: 'Bulk delete downloads',
    invalidate: invalidateCollectionDownloadDeletion,
  },
  'collection.download_all': {
    kind: 'collection.download_all',
    resourceType: 'collection',
    label: 'Bulk download',
    invalidate: invalidateCollectionFiles,
  },
  'collection.redownload_episodes': {
    kind: 'collection.redownload_episodes',
    resourceType: 'collection',
    label: 'Bulk delete and re-download',
    invalidate: invalidateCollectionFiles,
  },
  'movie.refresh_extras': {
    kind: 'movie.refresh_extras',
    resourceType: 'movie',
    label: 'Movie extra refresh',
    invalidate: invalidateMovie,
  },
  'movie.delete_downloads': {
    kind: 'movie.delete_downloads',
    resourceType: 'movie',
    label: 'Delete downloads',
    invalidate: invalidateMovieFiles,
  },
  'movie.redownload_media': {
    kind: 'movie.redownload_media',
    resourceType: 'movie',
    label: 'Re-download media',
    invalidate: invalidateMovieFiles,
  },
  'media_download.bulk_retry': {
    kind: 'media_download.bulk_retry',
    resourceType: 'media_download',
    label: 'Retry downloads',
    invalidate: invalidateMediaDownloadCollection,
  },
  'media_download.bulk_cancel': {
    kind: 'media_download.bulk_cancel',
    resourceType: 'media_download',
    label: 'Cancel downloads',
    invalidate: invalidateMediaDownloadCollection,
  },
  'media_download.bulk_delete_unavailable': {
    kind: 'media_download.bulk_delete_unavailable',
    resourceType: 'media_download',
    label: 'Delete unavailable download records',
    invalidate: invalidateMediaDownloadCollection,
  },
  'media.download': {
    kind: 'media.download',
    resourceType: 'media_download',
    label: 'Download',
    invalidate: invalidateMediaDownload,
  },
  'quick.download': {
    kind: 'quick.download',
    resourceType: 'quick_download',
    label: 'Quick download',
    invalidate: invalidateQuickDownloads,
  },
  'quick.delivered': {
    kind: 'quick.delivered',
    resourceType: 'quick_download',
    label: 'Quick download delivered',
    invalidate: invalidateQuickDownloads,
    dismissesToast: quickDownloadDeliveredToast,
  },
} satisfies Readonly<Record<string, FrontendOperationDefinition>>

export const operationNotificationDefinitions: OperationNotificationDefinitions =
  frontendOperationDefinitions

function taskLedgerQueryMatchesOperation(
  queryKey: readonly unknown[],
  operation: TaskOperationRead,
): boolean {
  if (queryKey[0] !== 'taskLedger') return false

  const lazyCollection = queryKey[1] === 'list'
  const resourceType = lazyCollection ? queryKey[3] : queryKey[2]
  if (
    resourceType !== undefined
    && resourceType !== null
    && resourceType !== operation.resourceType
  ) {
    return false
  }

  const resourceFilter = lazyCollection ? queryKey[4] : queryKey[3]
  if (resourceFilter === undefined || resourceFilter === null || operation.resourceId == null) {
    return true
  }
  if (typeof resourceFilter === 'number') return resourceFilter === operation.resourceId
  return Array.isArray(resourceFilter) && resourceFilter.includes(operation.resourceId)
}

/**
 * Refresh what the finished operations changed, all in one go.
 *
 * Every matching query refetches once, however many of the operations touch it.
 * One invalidation per operation would refetch a shared query (the library, the
 * collections) once per operation, each time cancelling the fetch before it,
 * which the server still answers in full.
 */
export async function invalidateForOperations(
  queryClient: QueryClient,
  operations: readonly TaskOperationRead[],
) {
  if (operations.length === 0) return

  const keys: InvalidationCollector = []
  for (const operation of operations) {
    frontendOperationDefinitions[
      operation.kind as keyof typeof frontendOperationDefinitions
    ]?.invalidate?.(operation, keys)
  }

  await queryClient.invalidateQueries({
    predicate: ({queryKey}) => (
      keys.some((key) => partialMatchKey(queryKey, key))
      || operations.some((operation) => taskLedgerQueryMatchesOperation(queryKey, operation))
    ),
  })
}
