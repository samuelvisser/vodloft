import {presentDownloadProgress} from './downloadProgress'
import {can, type Area} from './access'
import {
    type InfiniteData,
    keepPreviousData,
    QueryClient,
    queryOptions,
    useInfiniteQuery,
    useMutation,
    useQueries,
    useQuery,
    useQueryClient,
} from '@tanstack/react-query'
import {useEffect, useMemo, useRef, useState} from 'react'
import {saveEpisodePreviewToStorage, saveProfilesToStorage, saveCollectionsToStorage} from './cache'
import {forgetDeletedCollection} from './deletedCollection'
import {
    type LazyCollectionPage,
    type LazyCollectionPageRequest,
    contiguousLazyCollectionItems,
    lazyCollectionQueryKey,
    updateLazyCollectionEntities,
    useLazyCollection,
} from './lazyCollection'
import {useFrontendPuller} from './puller'
import {lookupSteps} from './progressPlan'
import {PlanSchema} from '../types/schemas/progress_plan'
import type {ProgressStep} from '../types/progress'
import {SitesSettingsReadSchema, type SitesSettingsRead} from '../types/schemas/siteSettings'
import {AttentionReadSchema, type AttentionRead} from '../types/schemas/attention'
import {
    CreatorEpisodePageReadSchema, CreatorOfferingsSchema, CreatorPageReadSchema, CreatorReadSchema, type CreatorPageRead, type CreatorRead,
    CollectionCreatorMatchSchema, type CollectionCreatorMatch,
} from '../types/schemas/creator'
import {ReconcileResultSchema, type ReconcileResult} from '../types/schemas/reconcile'
import {HealthChecksSchema, type HealthChecks, type HealthIssueKind} from '../types/schemas/collection_health'
import {downloadStatusesForApi} from './downloadStatusFilters'
import {
    episodeQueryKeys,
    fetchEpisodePage,
    seasonsQueryOptions,
    COLLECTION_EPISODE_PREVIEW_SIZE,
    collectionQueryOptions,
    collectionsQueryOptions,
} from './collectionQueryOptions'
import {
    LocalMediaProfileRead,
    LocalMediaProfileReadSchema,
    LocalMediaProfilesStorageRead,
    LocalMediaProfilesStorageReadSchema,
    DiskForecastReadSchema,
    LocalMediaProfileViewRead,
    LocalMediaProfileViewReadSchema,
} from "../types/schemas/local_media_profile";
import {LocalMediaProfileSitesReadSchema, type LocalMediaProfileSitesRead} from "../types/schemas/local_media_profile_base";
import {DownloadProfileRead, DownloadProfileReadSchema, DownloadProfileStatisticsSchema, OutOfScopePageSchema, OutOfScopePreviewSchema, SiteOptionsSchema, SkippedByFilterSchema, WaitingForCountdownSchema} from "../types/schemas/download_profile";
import {DownloadProfileReadView, DownloadProfileReadViewSchema} from "../types/schemas/download_profile_view";
import {ProfileIdsSchema} from '../types/schemas/profile_bulk'

import {StreamProfileReadView, StreamProfileReadViewSchema} from "../types/schemas/stream_profile_base";
import {StreamProfileSiteOptionsSchema} from "../types/schemas/stream_profile_site";
import {type StreamProfileScope} from "../types/schemas/stream_profile_fields";
import {CollectionRead, CollectionReadView, CollectionReadViewSchema} from "../types/schemas/collection";
import {
    EpisodeIndexedActivityRead,
    EpisodeIndexedActivityReadSchema,
    EpisodeRead,
    EpisodeReadSchema,
    SameVideoEpisodeSchema,
    EpisodeReadView,
    EpisodeReadViewPage,
} from "../types/schemas/episode";
import {EpisodeTypesSchema} from "../types/schemas/episode_type";
import {
    DownloadedLocalMediaProfileSchema,
    MediaDownloadDomainViewRead,
    MediaDownloadPageReadSchema,
    MediaDownloadViewRead,
    MediaDownloadViewReadSchema,
} from "../types/schemas/media_download";
import {TaskOperationRead} from "../types/schemas/operation";
import {MovieRead, MovieReadSchema} from "../types/schemas/movie";
import {VideoRead, VideoReadSchema} from "../types/schemas/video";
import {
    ApiKeyNoteRead, ApiKeyNoteReadSchema, ApiStatusRead, ApiStatusReadSchema, EpisodeTagRead, EpisodeTagReadSchema, PublishStatusLabelRead, PublishStatusLabelReadSchema, ProgramStatusRead,
    ProgramStatusReadSchema, ResolvedLinkRead,
    ResolvedLinkReadSchema, LinkFirstLookRead, LinkFirstLookReadSchema, MediaLinksReadSchema, MediaLinkCheckReadSchema, SearchResultsRead, SearchResultsReadSchema, CollectionDetailsRead, CollectionDetailsReadSchema, SourceSiteRead, SourceSiteReadSchema, SiteReadSchema, SourceRead, SiteAuthenticationRead, SiteAuthenticationReadSchema, CodeSignInRead, CodeSignInReadSchema, SiteChoiceRead, SiteChoiceReadSchema,
    SourceReadSchema,
    YtdlpOptionsReadSchema,
} from "../types/schemas/source";
import {
    DailywireCatalogMoviePageReadSchema,
    DailywireCatalogShowPageReadSchema,
    DailywireMovieRead,
    DailywireMovieReadSchema,
} from "../types/schemas/dailywire_catalog";
import {ApiError, apiJson, apiUrl, responseError, signInNeeded} from './api'
import {z} from 'zod'
import {profilePageSchema} from '../types/schemas/profile_page'
import {LibraryCountsSchema, LibraryPreferencesSchema, type LibraryPreferences} from '../types/schemas/library'

async function fetchJSON<T>(url: string, signal?: AbortSignal): Promise<T> {
    const r = await fetch(url, {signal, credentials: 'include'})
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    return r.json() as Promise<T>
}

async function fetchParsed<T>(
    url: string,
    schema: {parse(value: unknown): T},
    signal?: AbortSignal,
): Promise<T> {
    return schema.parse(await fetchJSON<unknown>(url, signal))
}

/** Profile lists are also read by the Add pages and by library managers picking a profile. */
function profileListsReadable(area: Area): boolean {
    return can(area) || can('add_media') || can('library', 'manage')
}

/** Every Site VODLoft knows that a Local Media Profile can be offered for. */
export function useLocalMediaProfileSites() {
    return useQuery<LocalMediaProfileSitesRead, Error, LocalMediaProfileSitesRead, readonly ['localMediaProfileSites']>({
        queryKey: ['localMediaProfileSites'] as const,
        enabled: profileListsReadable('local_media_profiles'),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/local-media-profiles/sites`,
            LocalMediaProfileSitesReadSchema,
            signal,
        ),
    })
}

/** When each download disk will be full, asked apart from the storage so it never holds up a page. */
export function useDiskForecasts(enabled: boolean) {
    return useQuery({
        queryKey: ['localMediaProfilesStorage', 'forecasts'] as const,
        enabled: enabled && can('local_media_profiles'),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/local-media-profiles/storage/forecasts`,
            z.array(DiskForecastReadSchema),
            signal,
        ),
        staleTime: 60 * 60 * 1000,
    })
}

/** The disk space the downloads of every Local Media Profile take together. */
export function useLocalMediaProfilesStorage() {
    return useQuery<LocalMediaProfilesStorageRead, Error, LocalMediaProfilesStorageRead, readonly ['localMediaProfilesStorage']>({
        queryKey: ['localMediaProfilesStorage'] as const,
        enabled: can('local_media_profiles'),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/local-media-profiles/storage`,
            LocalMediaProfilesStorageReadSchema,
            signal,
        ),
        refetchOnMount: 'always',
    })
}

export function useLocalMediaProfiles() {
    const result = useQuery<LocalMediaProfileRead[], Error, LocalMediaProfileRead[], readonly ['localMediaProfiles']>({
        queryKey: ['localMediaProfiles'] as const,
        enabled: profileListsReadable('local_media_profiles'),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/local-media-profiles`,
            LocalMediaProfileReadSchema.array(),
            signal,
        ),
        refetchOnMount: 'always',
    })
    useEffect(() => {
        if (result.data) saveProfilesToStorage(result.data)
    }, [result.data])
    return result
}

/** A row of the Local Media Profiles table. */
export type LocalMediaProfileTableRow = LocalMediaProfileRead & {storageSizeBytes: number}

/** The chips and search box of a profile table; an empty list leaves that filter off. */
export type ProfileTableFilters = {
    search?: string
    format?: readonly string[]
}

export type DownloadProfileTableFilters = ProfileTableFilters & {
    site?: readonly string[]
    status?: readonly string[]
    localMediaProfileId?: number | null
}

export type StreamProfileTableFilters = ProfileTableFilters & {
    site?: readonly string[]
    status?: readonly string[]
    streamsFrom?: readonly string[]
}

export type LocalMediaProfileTableFilters = ProfileTableFilters & {
    site?: readonly string[]
    usedFor?: readonly string[]
    storage?: readonly string[]
}

/** How many profile rows each table asks for at a time. */
export const PROFILE_TABLE_PAGE_SIZE = 50

/** The filters as the API reads them, with each list sorted so equal filters share one query. */
function profileTableParams(filters: Record<string, string | number | null | undefined | readonly string[]>) {
    const params: [string, string][] = []
    for (const [key, value] of Object.entries(filters).sort(([a], [b]) => a.localeCompare(b))) {
        const name = key.replace(/[A-Z]/g, (letter) => `_${letter.toLowerCase()}`)
        if (Array.isArray(value)) for (const item of [...value].sort()) params.push([name, item])
        else if (typeof value === 'string' ? value.trim() : value != null) params.push([name, String(value).trim()])
    }
    return params
}

function useProfileTable<T extends {id: string | number}, TItem>({
    prefix, path, filters, enabled, schema, toRow,
}: {
    prefix: readonly string[]
    path: string
    filters: Record<string, string | number | null | undefined | readonly string[]>
    enabled: boolean
    schema: {parse(value: unknown): {items: TItem[], limit: number, total: number, nextCursor?: string | null}}
    toRow: (item: TItem) => T
}) {
    const params = profileTableParams(filters)
    return useLazyCollection<T>({
        collectionPrefix: prefix,
        queryKey: [params] as const,
        initialCount: PROFILE_TABLE_PAGE_SIZE,
        batchSize: PROFILE_TABLE_PAGE_SIZE,
        enabled,
        fetchPage: async ({cursor, limit}, signal) => {
            const search = new URLSearchParams(params)
            search.set('limit', String(limit))
            if (cursor) search.set('cursor', cursor)
            const page = await fetchParsed(`${apiUrl()}/${path}?${search}`, schema, signal)
            return {...page, items: page.items.map(toRow)}
        },
    })
}

/**
 * Every profile id a table's filters match, for Select all in its bulk edit. ``path`` is the table's list, such
 * as ``download-profiles/as-view``, and ``prefix`` names the table. Loaded only while bulk edit is on.
 */
export function useProfileTableIds(
    prefix: string,
    path: string,
    filters: Record<string, string | number | null | undefined | readonly string[]>,
    enabled: boolean,
) {
    const params = profileTableParams(filters)
    return useQuery({
        queryKey: ['profileTableIds', prefix, params] as const,
        enabled,
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/${path}/ids?${new URLSearchParams(params)}`, ProfileIdsSchema, signal),
    })
}

/** The Sites of the collections a profile table has profiles for, which it can be filtered by. Reloads with the table. */
function useProfileTableSites(prefix: string, path: string, enabled: boolean) {
    return useQuery({
        queryKey: [prefix, 'sites'] as const,
        enabled,
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/${path}/sites`, SiteReadSchema.array(), signal),
    })
}

export function useDownloadProfileSites() {
    return useProfileTableSites('downloadProfilesView', 'download-profiles/as-view', profileListsReadable('download_profiles'))
}

export function useLocalMediaProfileTableSites() {
    return useProfileTableSites('localMediaProfilesView', 'local-media-profiles/as-view', profileListsReadable('local_media_profiles'))
}

export function useStreamProfileSites() {
    return useProfileTableSites('streamProfilesView', 'stream-profiles/as-view', can('stream_profiles') || can('library', 'manage'))
}

const LocalMediaProfileViewPageSchema = profilePageSchema(LocalMediaProfileViewReadSchema)
const DownloadProfileViewPageSchema = profilePageSchema(DownloadProfileReadViewSchema)
const StreamProfileViewPageSchema = profilePageSchema(StreamProfileReadViewSchema)

/** The Local Media Profiles table, 50 rows at a time in name order. */
export function useLocalMediaProfilesTable(filters: LocalMediaProfileTableFilters = {}) {
    return useProfileTable<LocalMediaProfileTableRow, LocalMediaProfileViewRead>({
        prefix: ['localMediaProfilesView'],
        path: 'local-media-profiles/as-view',
        filters,
        enabled: profileListsReadable('local_media_profiles'),
        schema: LocalMediaProfileViewPageSchema,
        toRow: ({profile, statistics}) => ({...profile, storageSizeBytes: statistics.storageSizeBytes}),
    })
}

export function useLocalMediaProfileView(slug?: string) {
    return useQuery<LocalMediaProfileViewRead, Error, LocalMediaProfileViewRead, readonly ['localMediaProfileView', string | undefined]>({
        queryKey: ['localMediaProfileView', slug] as const,
        enabled: !!slug,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/local-media-profiles/${encodeURIComponent(slug!)}/view`,
            LocalMediaProfileViewReadSchema,
            signal,
        ),
        refetchOnMount: 'always',
    })
}

/** The Download Profiles table, 50 rows at a time in collection title order. */
export function useDownloadProfilesTable(filters: DownloadProfileTableFilters = {}) {
    return useProfileTable<DownloadProfileReadView, DownloadProfileReadView>({
        prefix: ['downloadProfilesView'],
        path: 'download-profiles/as-view',
        filters,
        enabled: profileListsReadable('download_profiles'),
        schema: DownloadProfileViewPageSchema,
        toRow: (profile) => profile,
    })
}

/** Every Download Profile of one collection. */
export function useCollectionDownloadProfilesView(collectionSlug?: string) {
    return useQuery<DownloadProfileReadView[], Error, DownloadProfileReadView[], readonly ['downloadProfilesView', 'collection', string | undefined]>({
        queryKey: ['downloadProfilesView', 'collection', collectionSlug] as const,
        enabled: !!collectionSlug && profileListsReadable('download_profiles'),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/download-profiles/as-view/by-collection-slug/${encodeURIComponent(collectionSlug!)}`,
            DownloadProfileReadViewSchema.array(),
            signal,
        ),
        refetchOnMount: 'always',
    })
}

/** The Stream Profiles table, 50 rows at a time in collection title order. */
export function useStreamProfilesTable(filters: StreamProfileTableFilters = {}) {
    return useProfileTable<StreamProfileReadView, StreamProfileReadView>({
        prefix: ['streamProfilesView'],
        path: 'stream-profiles/as-view',
        filters,
        enabled: can('stream_profiles') || can('library', 'manage'),
        schema: StreamProfileViewPageSchema,
        toRow: (profile) => profile,
    })
}

/** Every Stream Profile of one collection that the user may see. */
export function useCollectionStreamProfilesView(collectionSlug?: string) {
    return useQuery<StreamProfileReadView[], Error, StreamProfileReadView[], readonly ['streamProfilesView', 'collection', string | undefined]>({
        queryKey: ['streamProfilesView', 'collection', collectionSlug] as const,
        enabled: !!collectionSlug && (can('stream_profiles') || can('library', 'manage')),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/stream-profiles/as-view/by-collection-slug/${encodeURIComponent(collectionSlug!)}`,
            StreamProfileReadViewSchema.array(),
            signal,
        ),
        refetchOnMount: 'always',
    })
}

export function useCollections() {
    const result = useQuery({...collectionsQueryOptions(), enabled: can('library')})
    useEffect(() => {
        if (result.data) saveCollectionsToStorage(result.data)
    }, [result.data])
    return result
}

export function useCollectionsView() {
    return useQuery<CollectionReadView[], Error, CollectionReadView[], readonly ['collectionsView']>({
        queryKey: ['collectionsView'] as const,
        enabled: can('library'),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/collections/as-view`,
            CollectionReadViewSchema.array(),
            signal,
        ),
        refetchOnMount: 'always',
    })
}

function libraryCountsQueryOptions() {
    return {
        queryKey: ['libraryCounts'] as const,
        queryFn: ({signal}: {signal: AbortSignal}) => fetchParsed(
            `${apiUrl()}/library/counts`,
            LibraryCountsSchema,
            signal,
        ),
    }
}

/**
 * How many items of each type the library holds. It answers long before the lists themselves,
 * so the library shows the tabs it will have right away instead of adding them as lists arrive.
 */
export function useLibraryCounts() {
    return useQuery({
        ...libraryCountsQueryOptions(),
        enabled: can('library'),
        refetchOnMount: 'always',
    })
}

export function useMovies() {
    return useQuery<MovieRead[], Error, MovieRead[], readonly ['movies']>({
        queryKey: ['movies'] as const,
        enabled: can('library'),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/movies`,
            MovieReadSchema.array(),
            signal,
        ),
        refetchOnMount: 'always',
    })
}

export function useVideos() {
    return useQuery<VideoRead[], Error, VideoRead[], readonly ['videos']>({
        queryKey: ['videos'] as const,
        enabled: can('library'),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/videos`,
            VideoReadSchema.array(),
            signal,
        ),
        refetchOnMount: 'always',
    })
}

/** Every Site the Library has collections, movies or videos from, by name. */
export function useLibrarySites() {
    const {data: collections} = useCollectionsView()
    const {data: movies} = useMovies()
    const {data: videos} = useVideos()
    return useMemo(() => {
        const names = new Map<string, string>()
        for (const item of [...(collections ?? []), ...(movies ?? []), ...(videos ?? [])]) {
            if (item.site) names.set(item.site.key, item.site.name)
        }
        return [...names].map(([key, name]) => ({key, name}))
            .sort((a, b) => a.name.localeCompare(b.name, undefined, {sensitivity: 'base'}))
    }, [collections, movies, videos])
}

export function useVideo(id?: number) {
    return useQuery<VideoRead, Error, VideoRead, readonly ['video', number | undefined]>({
        queryKey: ['video', id] as const,
        enabled: id !== undefined && Number.isFinite(id),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/videos/${id}`,
            VideoReadSchema,
            signal,
        ),
        refetchOnMount: 'always',
    })
}

/** Add a single video by its link, at the Source that recognised the link. */
export async function addVideo(url: string, sourceKey: string): Promise<VideoRead> {
    const response = await fetch(`${apiUrl()}/videos`, {
        method: 'POST',
        credentials: 'include',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({url, sourceKey}),
    })
    if (!response.ok) throw await responseError(response)
    return VideoReadSchema.parse(await response.json())
}

export function useSources() {
    return useQuery<SourceRead[], Error, SourceRead[], readonly ['sources']>({
        queryKey: ['sources'] as const,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/sources`,
            SourceReadSchema.array(),
            signal,
        ),
        staleTime: Infinity,
    })
}

/** The ids of the Sources the Library has media from. */
export function useSourcesInUse() {
    return useQuery<string[], Error, string[], readonly ['sourcesInUse']>({
        queryKey: ['sourcesInUse'] as const,
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/sources/in-use`, z.string().array(), signal),
    })
}

/** The Sources by id, with a name fallback for items whose Source is no longer registered. */
export function useSourceLookup() {
    const {data: sources} = useSources()
    return useMemo(() => {
        const byId = new Map((sources ?? []).map((source) => [source.id, source]))
        return {
            sources: sources ?? [],
            get: (id?: string | null) => (id ? byId.get(id) : undefined),
            name: (id?: string | null) => (id ? byId.get(id)?.name ?? id : ''),
        }
    }, [sources])
}

export function useSourceProgram(sourceId: string, enabled = true) {
    return useQuery<ProgramStatusRead, Error, ProgramStatusRead, readonly ['sourceProgram', string]>({
        queryKey: ['sourceProgram', sourceId] as const,
        enabled,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/sources/${encodeURIComponent(sourceId)}/program`,
            ProgramStatusReadSchema,
            signal,
        ),
    })
}

/** Fetch the latest version of the program a Source runs. */
export async function updateSourceProgram(sourceId: string): Promise<ProgramStatusRead> {
    const response = await fetch(`${apiUrl()}/sources/${encodeURIComponent(sourceId)}/program/update`, {
        method: 'POST',
        credentials: 'include',
    })
    if (!response.ok) throw await responseError(response)
    return ProgramStatusReadSchema.parse(await response.json())
}

/** Every Site VODLoft knows, with its sign-in, its cookies file and its API key. */
/** Whether a Site that takes an API key, such as YouTube, is added; of the given Source's key, or of any Source's.
 *  What is only about that key, such as how to spend the YouTube API quota, shows only then. */
export function useApiKeySiteAdded(sourceId?: string): boolean {
    const {data: sites} = useSiteAuthentication(can('sources', 'manage'))
    return !!sites?.some((site) => site.apiKeySourceKey !== null && (!sourceId || site.apiKeySourceKey === sourceId))
}

export function useSiteAuthentication(enabled = true) {
    return useQuery<SiteAuthenticationRead[], Error, SiteAuthenticationRead[], readonly ['siteAuthentication']>({
        queryKey: ['siteAuthentication'] as const,
        enabled,
        queryFn: async ({signal}) => SiteAuthenticationReadSchema.array().parse(
            await fetchJSON<unknown>(`${apiUrl()}/sources/authentication`, signal),
        ),
    })
}

/** Store the Site's cookies of a cookies.txt file, or remove the Site's cookies file with null. */
export async function saveSiteCookies(siteKey: string, content: string | null): Promise<SiteAuthenticationRead> {
    const response = await fetch(`${apiUrl()}/sources/authentication/${encodeURIComponent(siteKey)}/cookies`, {
        method: content === null ? 'DELETE' : 'PUT',
        credentials: 'include',
        headers: content === null ? undefined : {'Content-Type': 'application/json'},
        body: content === null ? undefined : JSON.stringify({content}),
    })
    if (!response.ok) throw await responseError(response)
    return SiteAuthenticationReadSchema.parse(await response.json())
}

/** Save and test the values of a Site's own API ('save'), test the stored ones ('test') or remove them ('remove'). */
export async function changeSiteApi(
    siteKey: string, action: 'save' | 'test' | 'remove', values?: Record<string, string>,
): Promise<SiteAuthenticationRead> {
    const base = `${apiUrl()}/sources/authentication/${encodeURIComponent(siteKey)}/api`
    const response = await fetch(action === 'test' ? `${base}/test` : base, {
        method: {save: 'PUT', test: 'POST', remove: 'DELETE'}[action],
        credentials: 'include',
        headers: action === 'save' ? {'Content-Type': 'application/json'} : undefined,
        body: action === 'save' ? JSON.stringify({values}) : undefined,
    })
    if (response.status === 422) await throwApiKeyRejection(response)
    if (!response.ok) throw await responseError(response)
    return SiteAuthenticationReadSchema.parse(await response.json())
}

/** The address of a Site's account sign-in. */
const accountUrl = (siteKey: string) => `${apiUrl()}/sources/authentication/${encodeURIComponent(siteKey)}/account`

/** Ask the Site for a code to sign in with on its own page. */
export async function startCodeSignIn(siteKey: string): Promise<CodeSignInRead> {
    const response = await fetch(`${accountUrl(siteKey)}/code`, {method: 'POST', credentials: 'include'})
    if (!response.ok) throw await responseError(response)
    return CodeSignInReadSchema.parse(await response.json())
}

/** A sign-in with a code that ended without signing in: the code ran out, was turned down, or was cancelled. */
export class CodeSignInEndedError extends Error {}

/** Wait until the user entered the code of a sign-in that started. */
export async function finishCodeSignIn(siteKey: string, flowId: string, signal: AbortSignal): Promise<SiteAuthenticationRead> {
    const response = await fetch(`${accountUrl(siteKey)}/code/${encodeURIComponent(flowId)}`, {
        method: 'POST', credentials: 'include', signal,
    })
    if (response.status === 410) {
        const body = await response.json().catch(() => null)
        throw new CodeSignInEndedError(typeof body?.detail === 'string' ? body.detail : 'The code is no longer valid.')
    }
    if (!response.ok) throw await responseError(response)
    return SiteAuthenticationReadSchema.parse(await response.json())
}

/** Stop waiting for the code of a sign-in that started. */
export async function cancelCodeSignIn(siteKey: string, flowId: string): Promise<void> {
    await fetch(`${accountUrl(siteKey)}/code/${encodeURIComponent(flowId)}`, {method: 'DELETE', credentials: 'include'})
}

/** Forget the account sign-in on a Site. */
export async function signOutOfSite(siteKey: string): Promise<SiteAuthenticationRead> {
    const response = await fetch(accountUrl(siteKey), {method: 'DELETE', credentials: 'include'})
    if (!response.ok) throw await responseError(response)
    return SiteAuthenticationReadSchema.parse(await response.json())
}

/** Remove a Site that has nothing in VODLoft, with its cookies file, from every list of Sites. */
export function useRemoveSite() {
    const queryClient = useQueryClient()
    return async (siteKey: string) => {
        const response = await fetch(`${apiUrl()}/sources/sites/${encodeURIComponent(siteKey)}`, {
            method: 'DELETE',
            credentials: 'include',
        })
        if (!response.ok) throw await responseError(response)
        await Promise.all([
            queryClient.invalidateQueries({queryKey: ['siteAuthentication']}),
            queryClient.invalidateQueries({queryKey: ['sitesSettings']}),
            queryClient.invalidateQueries({queryKey: ['sourceSites']}),
            queryClient.invalidateQueries({queryKey: ['localMediaProfileSites']}),
            // A profile only for movies shows only while a Site that has movies is added.
            queryClient.invalidateQueries({queryKey: ['localMediaProfilesView']}),
            queryClient.invalidateQueries({queryKey: ['siteChoices']}),
            // Add Media only offers the search of a Site that is added.
            queryClient.invalidateQueries({queryKey: ['sources']}),
            // An importer for a program made for one Site, such as WireLoft, is offered only while that Site is added.
            queryClient.invalidateQueries({queryKey: ['importers']}),
        ])
    }
}

/** The yt-dlp options a Source gives every download. */
export function useSourceYtdlpOptions(sourceId: string) {
    return useQuery<string, Error, string, readonly ['sourceYtdlpOptions', string]>({
        queryKey: ['sourceYtdlpOptions', sourceId] as const,
        queryFn: async ({signal}) => (await fetchParsed(
            `${apiUrl()}/sources/${encodeURIComponent(sourceId)}/ytdlp-options`,
            YtdlpOptionsReadSchema,
            signal,
        )).text,
    })
}

/** Store the yt-dlp options a Source gives every download. A refused line comes back as the error. */
export async function saveSourceYtdlpOptions(sourceId: string, text: string): Promise<string> {
    const response = await fetch(`${apiUrl()}/sources/${encodeURIComponent(sourceId)}/ytdlp-options`, {
        method: 'PUT',
        credentials: 'include',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({text}),
    })
    if (response.status === 422) {
        const body = await response.json().catch(() => null)
        const problem = (body?.detail ?? [])[0]
        throw new Error(problem?.msg ? String(problem.msg).replace(/^Value error, /, '') : 'These options could not be saved')
    }
    if (!response.ok) throw await responseError(response)
    return YtdlpOptionsReadSchema.parse(await response.json()).text
}

/** The tags a Source gives episodes of the show at ``url``, or of any of its shows without one. */
/** A Source's episode tags for the collection at ``url``; with ``collectionType``, the main one is named as a collection
 *  of that type names its episodes. */
/** The episode tags of a Source, for a link at it. Add collection's first page starts it for the collection it shows,
 * so the later pages have it ready. */
export function episodeTagsQuery(sourceKey?: string | null, url?: string | null, collectionType?: string | null) {
    return queryOptions<EpisodeTagRead[], Error, EpisodeTagRead[], readonly ['episodeTags', string, string | null, string | null]>({
        queryKey: ['episodeTags', sourceKey ?? '', url ?? null, collectionType ?? null] as const,
        enabled: !!sourceKey,
        staleTime: Infinity,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/sources/${encodeURIComponent(sourceKey ?? '')}/episode-tags?`
            + new URLSearchParams({...(url ? {url} : {}), ...(collectionType ? {collection_type: collectionType} : {})}),
            EpisodeTagReadSchema.array(),
            signal,
        ),
    })
}

export function useEpisodeTags(sourceKey?: string | null, url?: string | null, collectionType?: string | null) {
    return useQuery(episodeTagsQuery(sourceKey, url, collectionType))
}

/** What a Source calls each publish status, by status. */
export function usePublishStatusLabels(sourceKey?: string | null) {
    return useQuery<PublishStatusLabelRead[], Error, Record<string, PublishStatusLabelRead>, readonly ['publishStatusLabels', string]>({
        queryKey: ['publishStatusLabels', sourceKey ?? ''] as const,
        enabled: !!sourceKey,
        staleTime: Infinity,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/sources/${encodeURIComponent(sourceKey ?? '')}/publish-statuses`,
            PublishStatusLabelReadSchema.array(),
            signal,
        ),
        select: (labels) => Object.fromEntries(labels.map((label) => [label.status, label])),
    })
}

/** The episode tags of a saved show, or of a show about to be added from ``sourceKey`` at ``url``. */
export function useCollectionEpisodeTags({collectionId, collectionSlug, sourceKey, url}: {
    collectionId?: number, collectionSlug?: string, sourceKey?: string, url?: string,
}) {
    const {data: collections} = useCollections()
    const collection = collectionId !== undefined
        ? collections?.find((item) => item.id === collectionId)
        : collectionSlug ? collections?.find((item) => item.slug === collectionSlug) : undefined
    return useEpisodeTags(collection?.sourceKey ?? sourceKey, collection?.sharingUrl ?? url, collection?.type)
}

/** The episode tags that a saved collection's episodes actually have, in its Source's order. */
export function useEpisodeTagsInCollection(collectionSlug?: string) {
    return useQuery<EpisodeTagRead[], Error, EpisodeTagRead[], readonly ['collectionEpisodeTags', string]>({
        queryKey: ['collectionEpisodeTags', collectionSlug ?? ''] as const,
        enabled: !!collectionSlug,
        refetchOnMount: 'always',
        // Without the tags the type filter is missing, so ride out a backend that restarts.
        retry: 4,
        refetchOnWindowFocus: (query) => query.state.status === 'error',
        refetchOnReconnect: (query) => query.state.status === 'error',
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/collections/${encodeURIComponent(collectionSlug!)}/episode-tags`,
            EpisodeTagReadSchema.array(),
            signal,
        ),
    })
}

const CollectionLockedSchema = z.object({count: z.int()})

/** How many of a Collection's episodes the Source refused for lack of an access, such as a channel membership. */
export function useCollectionLocked(collectionSlug?: string, enabled = true) {
    return useQuery<number, Error, number, readonly ['collectionLocked', string]>({
        queryKey: ['collectionLocked', collectionSlug ?? ''] as const,
        enabled: !!collectionSlug && enabled,
        queryFn: async ({signal}) => (await fetchParsed(
            `${apiUrl()}/collections/${encodeURIComponent(collectionSlug!)}/locked`,
            CollectionLockedSchema,
            signal,
        )).count,
    })
}

export function useSourceApi(sourceId: string, enabled = true) {
    return useQuery<ApiStatusRead, Error, ApiStatusRead, readonly ['sourceApi', string]>({
        queryKey: ['sourceApi', sourceId] as const,
        enabled,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/sources/${encodeURIComponent(sourceId)}/api`,
            ApiStatusReadSchema,
            signal,
        ),
        refetchInterval: 60_000,
    })
}

/** The service did not accept an API key; ``fixUrl`` is where the user can fix it. */
export class ApiKeyRejectedError extends Error {
    constructor(message: string, readonly fixUrl: string | null) {
        super(message)
    }
}

/** Throw the refusal of an API key or a Site's API values, an item of the API's error list, with where to fix it. */
async function throwApiKeyRejection(response: Response): Promise<void> {
    const body = await response.clone().json().catch(() => null)
    const item = Array.isArray(body?.detail) ? body.detail[0] : null
    if (typeof item?.msg === 'string') throw new ApiKeyRejectedError(item.msg, item.ctx?.fixUrl ?? null)
}

/** Save and test a new key ('save'), test the stored one ('test') or remove it ('remove'). */
export async function changeSourceApiKey(
    sourceId: string, action: 'save' | 'test' | 'remove', key?: string,
): Promise<ApiStatusRead> {
    const base = `${apiUrl()}/sources/${encodeURIComponent(sourceId)}/api/key`
    const response = await fetch(action === 'test' ? `${base}/test` : base, {
        method: {save: 'PUT', test: 'POST', remove: 'DELETE'}[action],
        credentials: 'include',
        headers: action === 'save' ? {'Content-Type': 'application/json'} : undefined,
        body: action === 'save' ? JSON.stringify({key}) : undefined,
    })
    if (response.status === 422) await throwApiKeyRejection(response)
    if (!response.ok) throw await responseError(response)
    return ApiStatusReadSchema.parse(await response.json())
}

/** The Sites whose API key would speed up what is in the Library while there is none, for the note on Home. */
export function useApiKeyNotes() {
    return useQuery<ApiKeyNoteRead[], Error, ApiKeyNoteRead[], readonly ['apiKeyNotes']>({
        queryKey: ['apiKeyNotes'] as const,
        enabled: can('sources', 'manage'),
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/sources/api-key-notes`, ApiKeyNoteReadSchema.array(), signal),
    })
}

/** Put the note on Home that asks for an API key off for a week, or never show it again. */
export async function putOffApiKeyNotes(action: 'later' | 'never'): Promise<void> {
    const response = await fetch(`${apiUrl()}/sources/api-key-notes`, {
        method: 'POST', credentials: 'include', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({action}),
    })
    if (!response.ok) throw await responseError(response)
}

/** What needs attention on Home that VODLoft stores until it is fixed, such as a destination that keeps failing. */
export function useAttention() {
    return useQuery<AttentionRead[], Error, AttentionRead[], readonly ['attention']>({
        queryKey: ['attention'] as const,
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/attention`, AttentionReadSchema.array(), signal),
        refetchInterval: 60_000,
    })
}

/** Every Site a Source is made for, and the Source VODLoft asks first for its links. */
export function useSourceSites() {
    return useQuery<SourceSiteRead[], Error, SourceSiteRead[], readonly ['sourceSites']>({
        queryKey: ['sourceSites'] as const,
        queryFn: async ({signal}) => {
            const value = await fetchJSON<unknown>(`${apiUrl()}/sources/sites`, signal)
            return SourceSiteReadSchema.array().parse(value)
        },
    })
}

/** The popular Sites VODLoft suggests, then every other Site it knows, to pick the ones the user uses from. */
export function useSiteChoices() {
    return useQuery<SiteChoiceRead[], Error, SiteChoiceRead[], readonly ['siteChoices']>({
        queryKey: ['siteChoices'] as const,
        queryFn: async ({signal}) => {
            const value = await fetchJSON<unknown>(`${apiUrl()}/sources/site-choices`, signal)
            return SiteChoiceReadSchema.array().parse(value)
        },
    })
}

/** The settings a Site can have of its own, and every Site VODLoft has seen with the ones it shows. */
export function useSitesSettings() {
    return useQuery<SitesSettingsRead, Error, SitesSettingsRead, readonly ['sitesSettings']>({
        queryKey: ['sitesSettings'] as const,
        queryFn: async ({signal}) => {
            const value = await fetchJSON<unknown>(`${apiUrl()}/settings/sites`, signal)
            return SitesSettingsReadSchema.parse(value)
        },
    })
}

/** Choose the Source to ask first for a Site's links; ``null`` goes back to the default. */
export async function saveSourceSite(key: string, preferredSourceKey: string | null): Promise<SourceSiteRead> {
    const response = await fetch(`${apiUrl()}/sources/sites/${encodeURIComponent(key)}`, {
        method: 'PUT',
        credentials: 'include',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({preferredSourceKey}),
    })
    if (!response.ok) throw await responseError(response)
    return SourceSiteReadSchema.parse(await response.json())
}

/** Collections and videos on a Site a Source searches, whose name matches the query. */
export function useSourceSearch(sourceId: string | undefined, siteKey: string | undefined, query: string) {
    return useQuery<SearchResultsRead, Error, SearchResultsRead, readonly ['sourceSearch', string | undefined, string | undefined, string]>({
        queryKey: ['sourceSearch', sourceId, siteKey, query] as const,
        enabled: !!sourceId && !!siteKey && !!query,
        queryFn: async ({signal}) => {
            const params = new URLSearchParams({site: siteKey!, q: query})
            const response = await fetch(
                `${apiUrl()}/sources/${encodeURIComponent(sourceId!)}/search?${params}`,
                {signal, credentials: 'include'},
            )
            if (!response.ok) throw await responseError(response)
            return SearchResultsReadSchema.parse(await response.json())
        },
        staleTime: 5 * 60 * 1000,
        retry: false,
    })
}

/** Which Source recognises a link, for pages that need to know before anything is added. */
/** ``onSite`` hears the name of the Site the lookup asks, as soon as the lookup starts. */
export function useResolvedLink(url: string | undefined, onSite?: (siteName: string) => void) {
    return useQuery<ResolvedLinkRead, Error, ResolvedLinkRead, readonly ['resolvedLink', string | undefined]>({
        queryKey: ['resolvedLink', url] as const,
        enabled: !!url,
        queryFn: ({signal}) => resolveLink(url!, signal, undefined, {onSite}),
        staleTime: 5 * 60 * 1000,
        retry: false,
    })
}

/** Which of the links are on a Site VODLoft knows for media, so a description links only those to Add media. */
export function useMediaLinks(urls: string[]) {
    const enabled = urls.length > 0 && can('add_media')
    return useQuery<Set<string>, Error, Set<string>, readonly ['mediaLinks', string[]]>({
        queryKey: ['mediaLinks', urls] as const,
        enabled,
        queryFn: async ({signal}) => {
            const response = await fetch(`${apiUrl()}/sources/media-links`, {
                method: 'POST',
                credentials: 'include',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({urls}),
                signal,
            })
            if (!response.ok) throw await responseError(response)
            return new Set(MediaLinksReadSchema.parse(await response.json()).urls)
        },
        staleTime: 30 * 60 * 1000,
        retry: false,
    })
}

/** Which of ``urls`` Add media finds something to add at, each known as soon as its own check is done. The checks
 * look the links up at their Sites, which takes a while, so they run after the page has shown. */
export function useWorkingMediaLinks(urls: string[]): Set<string> {
    return useQueries({
        queries: urls.map((url) => ({
            queryKey: ['mediaLinkCheck', url] as const,
            queryFn: async ({signal}: {signal: AbortSignal}) => {
                const response = await fetch(`${apiUrl()}/sources/media-links/check`, {
                    method: 'POST',
                    credentials: 'include',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({url}),
                    signal,
                })
                if (!response.ok) throw await responseError(response)
                return MediaLinkCheckReadSchema.parse(await response.json()).works
            },
            staleTime: 30 * 60 * 1000,
            retry: false,
        })),
        combine: (results) => new Set(urls.filter((_url, index) => results[index].data === true)),
    })
}

/** A collection to add, at a Source that lists its episodes. */
/** The query of a collection as a Source lists it, as the first page of Add collection asks for it. Add media
 * starts it as soon as it knows the collection, so that page has it ready, or nearly so, when it opens. */
export function listedCollectionQuery(sourceId: string | undefined, url: string | undefined) {
    return queryOptions<CollectionDetailsRead, Error, CollectionDetailsRead, readonly ['listedCollection', string | undefined, string | undefined]>({
        queryKey: ['listedCollection', sourceId, url] as const,
        enabled: !!sourceId && !!url,
        queryFn: async ({signal}) => {
            const params = new URLSearchParams({url: url!})
            const response = await fetch(
                `${apiUrl()}/sources/${encodeURIComponent(sourceId!)}/collection?${params}`,
                {signal, credentials: 'include'},
            )
            if (!response.ok) throw await responseError(response)
            return CollectionDetailsReadSchema.parse(await response.json())
        },
        staleTime: 5 * 60 * 1000,
        retry: false,
    })
}

export function useListedCollectionDetails(sourceId: string | undefined, url: string | undefined) {
    return useQuery(listedCollectionQuery(sourceId, url))
}

/** Reads a lookup's answer, such as a creator's or a link's, sent a line of JSON at a time: tells ``onPlan`` the steps of the lookup's plan each
 * time it changes, ``onPreview`` a quick first look at what it is finding when one comes, and ``onSite`` the name of
 * the Site it asks, and returns the result line after them. */
async function readLookup(
    response: Response,
    {onPlan, onPreview, onSite}: {onPlan: (steps: ProgressStep[]) => void, onPreview?: (preview: unknown) => void, onSite?: (siteName: string) => void},
): Promise<Record<string, unknown>> {
    if (!response.ok || !response.body) throw await responseError(response)
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
    let buffered = ''
    for (;;) {
        const {value, done} = await reader.read()
        buffered += value ?? ''
        const lines = buffered.split('\n')
        buffered = done ? '' : lines.pop() ?? ''
        for (const line of lines.filter((item) => item.trim())) {
            const message = JSON.parse(line) as Record<string, unknown>
            if (message.plan) onPlan(lookupSteps(PlanSchema.parse(message.plan)))
            else if (message.preview) onPreview?.(message.preview)
            else if (typeof message.site === 'string') onSite?.(message.site)
            else if (typeof message.error === 'string') throw new ApiError(message.error, 502, signInNeeded(message))
            else return message
        }
        if (done) throw new ApiError('The lookup stopped before it was done', 502)
    }
}

export function useCreators() {
    return useQuery<CreatorRead[], Error, CreatorRead[], readonly ['creators']>({
        queryKey: ['creators'] as const,
        enabled: can('library'),
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/creators`, CreatorReadSchema.array(), signal),
        // Opening a creator or one of its collections changes the Library's Recently used order.
        refetchOnMount: 'always',
    })
}

export function useCreator(slug: string | undefined) {
    return useQuery<CreatorPageRead, Error, CreatorPageRead, readonly ['creator', string | undefined]>({
        queryKey: ['creator', slug] as const,
        enabled: !!slug && can('library'),
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/creators/${encodeURIComponent(slug ?? '')}`, CreatorPageReadSchema, signal),
    })
}

const CREATOR_EPISODE_PAGE_SIZE = 12

/** The episodes of all of a creator's collections, newest first, a page at a time. */
export function useCreatorEpisodes(slug: string | undefined) {
    return useInfiniteQuery({
        queryKey: ['creator', slug, 'episodes'] as const,
        enabled: !!slug && can('library'),
        initialPageParam: null as string | null,
        queryFn: ({pageParam, signal}) => {
            const params = new URLSearchParams({limit: String(CREATOR_EPISODE_PAGE_SIZE)})
            if (pageParam) params.set('cursor', pageParam)
            return fetchParsed(`${apiUrl()}/creators/${encodeURIComponent(slug ?? '')}/episodes?${params}`, CreatorEpisodePageReadSchema, signal)
        },
        getNextPageParam: (lastPage) => lastPage.nextCursor ?? undefined,
    })
}

/** What the creator has at their Sites beside their channel, such as a Daily Wire host's shows and movies, with what
 * the Library has of it. Slow: asks each Site. */
export function useCreatorOfferings(slug: string | undefined, enabled: boolean) {
    return useQuery({
        queryKey: ['creator', slug, 'offerings'] as const,
        enabled: enabled && !!slug && can('library'),
        staleTime: 5 * 60 * 1000,
        retry: false,
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/creators/${encodeURIComponent(slug ?? '')}/offerings`, CreatorOfferingsSchema, signal),
    })
}

/** Add movies of one of a creator's accounts to the Library, when they aren't in it yet, and to the creator. Answers
 * with the creator's page. */
export async function addCreatorMovies(slug: string, accountId: number, refs: string[]): Promise<CreatorPageRead> {
    const response = await fetch(`${apiUrl()}/creators/${encodeURIComponent(slug)}/accounts/${accountId}/movies`, {
        method: 'POST',
        credentials: 'include',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({refs}),
    })
    if (!response.ok) throw await responseError(response)
    return CreatorPageReadSchema.parse(await response.json())
}

/** Move the Moved episodes of a collection or episode, with whether the collection numbers its episodes again. */
/** Move what the Move dialog showed: ``fingerprint`` is the preview the user agreed to, and the move is refused (409)
 * when it would now do something else that matters. */
export async function reconcile(path: string, renumber: Record<string, boolean>, fingerprint?: string): Promise<ReconcileResult> {
    const response = await fetch(`${apiUrl()}${path}/reconcile`, {
        method: 'POST',
        credentials: 'include',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({renumber, fingerprint}),
    })
    if (!response.ok) throw await responseError(response)
    return ReconcileResultSchema.parse(await response.json())
}

/** The checks of the collection health check, and which are on. */
export function useHealthChecks(enabled = true) {
    return useQuery({
        queryKey: ['collectionHealth', 'checks'],
        enabled,
        queryFn: ({signal}) => apiJson('/collections/health/checks', (data) => HealthChecksSchema.parse(data), {signal}),
    })
}

/** Turn one check of the collection health check on or off. */
export function setHealthCheck(kind: HealthIssueKind, on: boolean): Promise<HealthChecks> {
    return apiJson(`/collections/health/checks/${kind}`, (data) => HealthChecksSchema.parse(data), {method: 'PUT', json: {on}})
}

/** Show every suggestion the user put off or dismissed again. */
export function resetHealthDismissals(): Promise<HealthChecks> {
    return apiJson('/collections/health/dismissals', (data) => HealthChecksSchema.parse(data), {method: 'DELETE'})
}

/** Hide a tip from Home for a week, or for as long as it is open. */
export async function putOffAttention(id: number, until: 'later' | 'dismiss'): Promise<void> {
    const response = await fetch(apiUrl(`/attention/${id}/put-off`), {
        method: 'POST', credentials: 'include', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({until}),
    })
    if (!response.ok) throw await responseError(response)
}

/** Group the collections of a suggestion under their creator. Answers with the creator's slug. */
export function groupCreatorSuggestion(siteKey: string, ref: string): Promise<string> {
    return apiJson(`/collections/health/creators/${encodeURIComponent(siteKey)}/${encodeURIComponent(ref)}/group`, (data) => z.object({creatorSlug: z.string()}).parse(data).creatorSlug, {method: 'POST'})
}

/** Make one of a creator's accounts a creator of their own again, with its collections. Answers with the new
 * creator's page. */
export async function splitCreatorAccount(slug: string, accountId: number): Promise<CreatorPageRead> {
    const response = await fetch(`${apiUrl()}/creators/${encodeURIComponent(slug)}/accounts/${accountId}/split`, {
        method: 'POST',
        credentials: 'include',
    })
    if (!response.ok) throw await responseError(response)
    return CreatorPageReadSchema.parse(await response.json())
}

/** Make another creator in the Library, who is the same person or group, a part of this one. Answers with this
 * creator's page. */
export async function combineCreators(slug: string, otherSlug: string): Promise<CreatorPageRead> {
    const response = await fetch(`${apiUrl()}/creators/${encodeURIComponent(slug)}/combine`, {
        method: 'POST',
        credentials: 'include',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({otherSlug}),
    })
    if (!response.ok) throw await responseError(response)
    return CreatorPageReadSchema.parse(await response.json())
}

function collectionCreatorPath(slug: string, rest = ''): string {
    return `${apiUrl()}/collections/${encodeURIComponent(slug)}/creator${rest}`
}

/** The creator behind a channel collection's link, with the steps of looking it up so far. Slow: asks the Site. */
export function useCollectionCreatorMatch(slug: string, enabled: boolean) {
    const [steps, setSteps] = useState<ProgressStep[]>([])
    const query = useQuery<CollectionCreatorMatch, Error>({
        queryKey: ['collection-creator-match', slug] as const,
        enabled,
        retry: false,
        staleTime: 60_000,
        queryFn: async ({signal}) => {
            setSteps([])
            const response = await fetch(collectionCreatorPath(slug, '/match'), {credentials: 'include', signal})
            const result = await readLookup(response, {onPlan: setSteps})
            return CollectionCreatorMatchSchema.parse(result.match)
        },
    })
    return {...query, steps}
}

/** Add the channel collection to the creator behind its link, adding the creator when they aren't in the Library,
 * or take it out of its creator. ``lookupId`` uses what a match found instead of asking the Site again. */
export async function setCollectionCreator(slug: string, inCreator: boolean, lookupId?: string | null): Promise<void> {
    const response = await fetch(collectionCreatorPath(slug), inCreator
        ? {method: 'POST', credentials: 'include', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({lookupId})}
        : {method: 'DELETE', credentials: 'include'})
    if (!response.ok) throw await responseError(response)
}

/** Add a collection to a creator in the Library that its link is not on, such as an artist whose music videos are
 * on their label's channel. */
export async function addCollectionToCreator(slug: string, creatorSlug: string): Promise<void> {
    const response = await fetch(collectionCreatorPath(slug), {
        method: 'POST', credentials: 'include', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({creatorSlug}),
    })
    if (!response.ok) throw await responseError(response)
}

/** Ask the backend which Source recognises a link, and what it points to. ``sourceKey`` asks only that Source.
 * ``onPlan`` hears the steps of the lookup as it goes, such as asking yt-dlp, and ``onPreview`` a quick first look
 * at the link, such as a YouTube video's title and thumbnail, when one comes before the lookup is done. */
export async function resolveLink(
    url: string, signal?: AbortSignal, sourceKey?: string,
    {onPlan = () => {}, onPreview = () => {}, onSite}: {
        onPlan?: (steps: ProgressStep[]) => void, onPreview?: (preview: LinkFirstLookRead) => void, onSite?: (siteName: string) => void,
    } = {},
): Promise<ResolvedLinkRead> {
    const response = await fetch(`${apiUrl()}/sources/resolve`, {
        method: 'POST',
        credentials: 'include',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(sourceKey ? {url, sourceKey} : {url}),
        signal,
    })
    const result = await readLookup(response, {onPlan, onSite, onPreview: (preview) => onPreview(LinkFirstLookReadSchema.parse(preview))})
    return ResolvedLinkReadSchema.parse(result.link)
}

const DAILYWIRE_CATALOG_PAGE_SIZE = 24

export function useDailywireShowCatalog(search: string, grouping: 'host' | 'alphabetical', enabled = true) {
    return useInfiniteQuery({
        queryKey: ['dailywireCatalog', 'collections', search, grouping] as const,
        enabled,
        initialPageParam: 0,
        queryFn: async ({pageParam, signal}) => {
            const params = new URLSearchParams({
                offset: String(pageParam),
                limit: String(DAILYWIRE_CATALOG_PAGE_SIZE),
                grouping,
            })
            if (search) params.set('search', search)
            const value = await fetchJSON<any>(
                `${apiUrl()}/dailywire/catalog/shows?${params}`,
                signal,
            )
            return DailywireCatalogShowPageReadSchema.parse(value)
        },
        getNextPageParam: (lastPage) => lastPage.hasMore
            ? lastPage.offset + lastPage.items.length
            : undefined,
        staleTime: 5 * 60 * 1000,
        gcTime: 30 * 60 * 1000,
        refetchOnMount: false,
    })
}

export function useDailywireMovieCatalog(search: string, enabled = true) {
    return useInfiniteQuery({
        queryKey: ['dailywireCatalog', 'movies', search] as const,
        enabled,
        initialPageParam: 0,
        queryFn: async ({pageParam, signal}) => {
            const params = new URLSearchParams({
                offset: String(pageParam),
                limit: String(DAILYWIRE_CATALOG_PAGE_SIZE),
            })
            if (search) params.set('search', search)
            const value = await fetchJSON<any>(
                `${apiUrl()}/dailywire/catalog/movies?${params}`,
                signal,
            )
            return DailywireCatalogMoviePageReadSchema.parse(value)
        },
        getNextPageParam: (lastPage) => lastPage.hasMore
            ? lastPage.offset + lastPage.items.length
            : undefined,
        staleTime: 5 * 60 * 1000,
        gcTime: 30 * 60 * 1000,
        refetchOnMount: false,
    })
}

export function useDailywireMovie(slug?: string) {
    return useQuery<any, Error, DailywireMovieRead, readonly ['dailywireMovie', string | undefined]>({
        queryKey: ['dailywireMovie', slug] as const,
        enabled: !!slug,
        queryFn: async ({signal}) => {
            const value = await fetchJSON<any>(
                `${apiUrl()}/dailywire/movies/${encodeURIComponent(slug!)}`,
                signal,
            )
            return DailywireMovieReadSchema.parse(value)
        },
        staleTime: 5 * 60 * 1000,
    })
}

export function useCollection(id?: string) {
    const qc = useQueryClient()
    const result = useQuery({
        ...collectionQueryOptions(id, qc),
        enabled: !!id,
    })
    // A collection deleted elsewhere, such as by a creator's Edit page, another tab or another device, can still be
    // in the cached collection list it starts from. When the server says it is gone, the caches that list it forget
    // it; the page itself is left as it is.
    const gone = result.error instanceof ApiError && result.error.status === 404
    useEffect(() => {
        if (gone && id) void forgetDeletedCollection(qc, id, {keepCollectionQuery: true})
    }, [gone, id, qc])
    return result
}

export function useEpisodePages(
    collectionSlug?: string,
    opts?: {
        pageSize?: number
        seasonId?: number | null
        /** Only episodes with these tags; empty means every episode. */
        episodeTypes?: readonly string[]
        /** Leave out the episodes that need an access VODLoft does not have. */
        hideLocked?: boolean
        /** Only episodes whose title has every word of it; empty means every episode. */
        search?: string
        enabled?: boolean
    },
) {
    const pageSize = opts?.pageSize ?? 36
    const seasonId = opts?.seasonId
    const episodeTypes = useMemo(() => [...(opts?.episodeTypes ?? [])].sort(), [opts?.episodeTypes])
    const hideLocked = opts?.hideLocked ?? false
    const search = opts?.search?.trim() ?? ''
    const result = useLazyCollection<EpisodeReadView, EpisodeReadViewPage>({
        collectionPrefix: episodeQueryKeys.forCollection(collectionSlug),
        queryKey: ['pages', seasonId ?? null, episodeTypes, hideLocked, search] as const,
        initialCount: pageSize,
        batchSize: pageSize,
        enabled: !!collectionSlug && seasonId !== null && (opts?.enabled ?? true),
        fetchPage: ({cursor, limit}, signal) => fetchEpisodePage(
            collectionSlug!,
            {
                cursor,
                limit,
                seasonId: seasonId ?? undefined,
                episodeTypes,
                hideLocked,
                search,
            },
            signal,
        ),
    })

    const firstPage = result.data?.pages[0]
    // The browser preview is of the whole collection, so only an unfiltered first page may replace it.
    const unfiltered = seasonId === undefined && episodeTypes.length === 0 && !hideLocked && !search
    useEffect(() => {
        if (!collectionSlug || !unfiltered || firstPage === undefined) return
        saveEpisodePreviewToStorage(
            collectionSlug,
            firstPage.items.slice(0, COLLECTION_EPISODE_PREVIEW_SIZE),
            Date.now(),
            firstPage.collectionTotal,
        )
    }, [firstPage, unfiltered, collectionSlug])

    return result
}

export function useEpisode(episodeId?: string) {
    return useQuery<EpisodeRead, Error, EpisodeRead, readonly ['episode', string | undefined]>({
        queryKey: ['episode', episodeId] as const,
        enabled: !!episodeId,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/episodes/${episodeId}`,
            EpisodeReadSchema,
            signal,
        ),
    })
}

/** Every episode of the episode's video in its collection, itself too, in season order: a video in several seasons,
 *  such as one in two playlists, has an episode in each, with downloads of its own. */
export function useSameVideo(episodeSlug?: string) {
    return useQuery({
        queryKey: ['episode', episodeSlug, 'sameVideo'] as const,
        enabled: !!episodeSlug,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/episodes/${encodeURIComponent(episodeSlug!)}/same-video`,
            SameVideoEpisodeSchema.array(),
            signal,
        ),
    })
}

/** The episode's type, and the types it can be given by hand. */
export function useEpisodeTypes(episodeSlug?: string, enabled = true) {
    return useQuery({
        queryKey: ['episode', episodeSlug, 'types'] as const,
        enabled: !!episodeSlug && enabled,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/episodes/${encodeURIComponent(episodeSlug!)}/type`,
            EpisodeTypesSchema,
            signal,
        ),
    })
}

export function useRecentlyIndexedEpisodes(limit = 7) {
    return useQuery<
        EpisodeIndexedActivityRead[],
        Error,
        EpisodeIndexedActivityRead[],
        readonly ['recentlyIndexedEpisodes', number]
    >({
        queryKey: ['recentlyIndexedEpisodes', limit] as const,
        enabled: can('library'),
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/episodes/as-view/recently-indexed?limit=${limit}`,
            EpisodeIndexedActivityReadSchema.array(),
            signal,
        ),
        placeholderData: keepPreviousData,
        refetchOnMount: 'always',
    })
}

export function useCollectionSeasons(collectionSlug?: string) {
    return useQuery({
        ...seasonsQueryOptions(collectionSlug),
        enabled: !!collectionSlug,
    })
}

/** One Download Profile with its Collection and Local Media Profile, as its page and edit form show it. */
export function useDownloadProfileView(id?: number) {
    return useQuery({
        queryKey: ['downloadProfileView', id] as const,
        enabled: id !== undefined,
        refetchOnMount: 'always',
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/download-profiles/as-view/${id}`, DownloadProfileReadViewSchema, signal),
    })
}

/** What a Download Profile's page counts: its downloads, and which of them its filters leave out. */
export function useDownloadProfileStatistics(id?: number) {
    return useQuery({
        queryKey: ['downloadProfileStatistics', id] as const,
        enabled: id !== undefined,
        refetchOnMount: 'always',
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/download-profiles/${id}/statistics`, DownloadProfileStatisticsSchema, signal),
    })
}

const OUT_OF_SCOPE_PAGE_SIZE = 50

/** The Download Profile's downloads that its filters leave out, a page at a time as the dialog that lists them scrolls. */
export function useDownloadProfileOutOfScope(id: number | undefined, enabled: boolean) {
    return useInfiniteQuery({
        queryKey: ['downloadProfileOutOfScope', id] as const,
        enabled: id !== undefined && enabled,
        refetchOnMount: 'always',
        initialPageParam: 0,
        queryFn: ({pageParam, signal}) => fetchParsed(
            `${apiUrl()}/download-profiles/${id}/out-of-scope-downloads?offset=${pageParam}&limit=${OUT_OF_SCOPE_PAGE_SIZE}`,
            OutOfScopePageSchema, signal,
        ),
        getNextPageParam: (lastPage) => lastPage.hasMore ? lastPage.offset + lastPage.items.length : undefined,
    })
}

/** The Which episodes lines of the edit form, before they are saved. */
export type OutOfScopePreviewBody = {downloadWithCountdown: boolean, filters: unknown[]}

/** The profile's downloads that saving the edit form's filters would newly leave out, a page at a time. */
export function downloadProfileOutOfScopePreviewQuery(id: number | undefined, body: OutOfScopePreviewBody | null) {
    return {
        queryKey: ['downloadProfileOutOfScopePreview', id, body] as const,
        initialPageParam: 0,
        queryFn: async ({pageParam, signal}: {pageParam: number, signal: AbortSignal}) => {
            const response = await fetch(
                `${apiUrl()}/download-profiles/${id}/out-of-scope-downloads/preview?offset=${pageParam}&limit=${OUT_OF_SCOPE_PAGE_SIZE}`,
                {method: 'POST', headers: {'Content-Type': 'application/json'}, credentials: 'include', body: JSON.stringify(body), signal},
            )
            if (!response.ok) throw new Error(`HTTP ${response.status}`)
            return OutOfScopePreviewSchema.parse(await response.json())
        },
        getNextPageParam: (lastPage: {hasMore: boolean, offset: number, items: unknown[]}) =>
            lastPage.hasMore ? lastPage.offset + lastPage.items.length : undefined,
        staleTime: Infinity,
    }
}

export function useDownloadProfileOutOfScopePreview(id: number | undefined, body: OutOfScopePreviewBody | null) {
    return useInfiniteQuery({...downloadProfileOutOfScopePreviewQuery(id, body), enabled: id !== undefined && body !== null})
}

/** Episodes of a Collection that its Download Profiles' own filters skip, with the filter. */
export function useSkippedByFilter(collectionId?: number) {
    return useQuery({
        queryKey: ['skippedByFilter', collectionId] as const,
        enabled: collectionId !== undefined,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/download-profiles/skipped-by-filter/${collectionId}`,
            SkippedByFilterSchema.array(),
            signal,
        ),
    })
}

/** Episodes of a Collection that still contain their countdown, which its Download Profiles download once it is gone. */
export function useWaitingForCountdown(collectionId?: number, enabled = true) {
    return useQuery({
        queryKey: ['waitingForCountdown', collectionId] as const,
        enabled: enabled && collectionId !== undefined,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/download-profiles/waiting-for-countdown/${collectionId}`,
            WaitingForCountdownSchema.array(),
            signal,
        ),
    })
}

/** Choices only some sites offer, for a saved Collection or for the link of one that is being added. */
/** What a collection's Site offers. Add collection's first page starts it for the collection it shows, so the next
 * page shows only the choices the Site has, without first showing them all. */
export function siteOptionsQuery({collectionId, sourceKey, url}: {collectionId?: number; sourceKey?: string; url?: string | null}) {
    return queryOptions({
        queryKey: ['siteOptions', collectionId, sourceKey, url] as const,
        enabled: collectionId !== undefined || (!!sourceKey && !!url),
        queryFn: ({signal}) => fetchParsed(
            collectionId !== undefined
                ? `${apiUrl()}/download-profiles/site-options/${collectionId}`
                : `${apiUrl()}/sources/${encodeURIComponent(sourceKey ?? '')}/site-options?url=${encodeURIComponent(url ?? '')}`,
            SiteOptionsSchema,
            signal,
        ),
        staleTime: Infinity,
    })
}

export function useSiteOptions(params: {collectionId?: number; sourceKey?: string; url?: string | null}) {
    return useQuery(siteOptionsQuery(params))
}

type StreamSiteOptionsParams = {
    type: 'rss' | 'iptv' | 'webdav'
    /** What the profile covers: the collection or chosen ones, every collection, or a Site's episodes. */
    scope?: StreamProfileScope
    collectionIds?: readonly number[]
    siteKey?: string | null
    /** For a saved profile its id, so each Site starts from the profile's own settings. */
    profileId?: number
    /** Or the link of a collection that is not saved yet, and its type, which names its episodes. */
    sourceKey?: string
    url?: string | null
    collectionType?: string
}

export function useStreamSiteOptions({
    type, scope = 'collection', collectionIds = [], siteKey, profileId, sourceKey, url, collectionType,
}: StreamSiteOptionsParams) {
    const linked = !!sourceKey && !!url
    const ready = linked || (scope === 'site' ? !!siteKey : scope === 'all' || collectionIds.length > 0)
    return useQuery({
        queryKey: ['streamSiteOptions', type, scope, collectionIds.join(','), siteKey, profileId, sourceKey, url, collectionType] as const,
        enabled: ready,
        queryFn: ({signal}) => {
            const params = new URLSearchParams({type})
            if (linked) {
                params.set('sourceKey', sourceKey ?? '')
                params.set('url', url ?? '')
                if (collectionType) params.set('collectionType', collectionType)
            } else {
                params.set('scope', scope)
                for (const id of collectionIds) params.append('collectionIds', String(id))
                if (siteKey) params.set('siteKey', siteKey)
                if (profileId !== undefined) params.set('profileId', String(profileId))
            }
            return fetchParsed(`${apiUrl()}/stream-profiles/site-options?${params}`, StreamProfileSiteOptionsSchema, signal)
        },
        refetchOnMount: 'always',
    })
}

/** The Sites a stream profile can cover every episode of. */
export function useStreamScopeSites(enabled = true) {
    return useQuery({
        queryKey: ['streamScopeSites'] as const,
        enabled,
        queryFn: ({signal}) => fetchParsed(`${apiUrl()}/stream-profiles/scope-sites`, SiteReadSchema.array(), signal),
    })
}

export function useDownloadProfilesByCollectionSlug(collectionSlug?: string) {
    return useQuery<DownloadProfileRead[], Error, DownloadProfileRead[], readonly ['downloadProfilesByCollectionSlug', string | undefined]>({
        queryKey: ['downloadProfilesByCollectionSlug', collectionSlug] as const,
        enabled: !!collectionSlug,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/download-profiles/by-collection-slug/${collectionSlug}`,
            DownloadProfileReadSchema.array(),
            signal,
        ),
        refetchOnMount: 'always',
    })
}

const ACTIVE_OPERATION_STATUSES = new Set(['QUEUED', 'RUNNING', 'WAITING'])

function contextString(operation: TaskOperationRead, key: string): string | null {
    const value = operation.context?.[key]
    return typeof value === 'string' ? value : null
}

function contextNumber(operation: TaskOperationRead, key: string): number | null {
    const value = operation.context?.[key]
    return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function contextBoolean(operation: TaskOperationRead, key: string): boolean | null {
    const value = operation.context?.[key]
    return typeof value === 'boolean' ? value : null
}

function progressMetaString(operation: TaskOperationRead | undefined, key: string): string | null {
    const value = operation?.progressMeta?.[key]
    return typeof value === 'string' ? value : null
}

function operationDate(value: string | null | undefined): Date | null {
    if (!value) return null
    const parsed = new Date(value)
    return Number.isNaN(parsed.getTime()) ? null : parsed
}

function operationForDownload(
    operations: readonly TaskOperationRead[],
    mediaDownloadId: number,
): TaskOperationRead | undefined {
    return operations.filter((operation) => (
        operation.kind === 'media.download'
        && operation.resourceType === 'media_download'
        && operation.resourceId === mediaDownloadId
    )).sort((left, right) => Date.parse(right.createdAt || '') - Date.parse(left.createdAt || ''))[0]

}

function presentDownload(
    download: MediaDownloadDomainViewRead,
    operation?: TaskOperationRead,
): MediaDownloadViewRead {
    const presentation = presentDownloadProgress(download, operation)
    const status = presentation.status
    const operationError = operation?.status === 'FAILED'
        ? (operation.error || operation.message || null)
        : null
    return {
        ...download,
        formatDownloaded: progressMetaString(operation, 'selected_format') ?? download.formatDownloaded,
        downloadStatus: status,
        presentation,
        operation,
        errorMessage: operationError || download.artifactError || download.latestTaskError,
        startedAt: operationDate(operation?.startedAt) || download.latestTaskStartedAt,
        finishedAt: operationDate(operation?.finishedAt) || download.downloadedAt || download.latestTaskFinishedAt,
        isRedownloadAttempt: operation
            ? contextBoolean(operation, 'is_redownload')
            : download.latestTaskIsRedownload,
    }
}

function syntheticDownload(operation: TaskOperationRead): MediaDownloadDomainViewRead | null {
    if (
        operation.kind !== 'media.download'
        || operation.resourceType !== 'media_download'
        || operation.resourceId == null
        || !ACTIVE_OPERATION_STATUSES.has(operation.status)
    ) {
        return null
    }

    const mediaItemId = contextNumber(operation, 'media_item_id')
    const localMediaProfileId = contextNumber(operation, 'local_media_profile_id')
    const sourceKey = contextString(operation, 'source_key')
    if (mediaItemId == null || localMediaProfileId == null || sourceKey == null) return null

    const createdAt = operationDate(operation.createdAt) || new Date()
    return {
        id: operation.resourceId,
        sourceKey,
        sourceFeatures: [],
        access: null,
        accessRefusedAt: null,
        accessCheckAt: null,
        accessLocked: false,
        accessGranted: false,
        accessLabel: null,
        accessDescription: null,
        removedByRetention: false,
        removedBy: null,
        type: contextString(operation, 'media_type') || 'episode',
        mediaItemId,
        localMediaProfileId,
        filePath: contextString(operation, 'file_path') || '',
        assets: [],
        artifactStatus: 'absent',
        artifactError: null,
        artifactSizeBytes: null,
        automaticRetrySuppressed: false,
        downloadedBytes: null,
        formatDownloaded: null,
        downloadedAt: null,
        firstDownloadedAt: null,
        canDelete: true,
        createdAt,
        updatedAt: operationDate(operation.updatedAt) || createdAt,
        mediaSlug: contextString(operation, 'media_slug'),
        mediaTitle: contextString(operation, 'media_title'),
        episodeSlug: contextString(operation, 'episode_slug'),
        episodeTitle: contextString(operation, 'episode_title'),
        episodeIdentifier: contextString(operation, 'episode_identifier'),
        collectionSlug: contextString(operation, 'collection_slug'),
        collectionTitle: contextString(operation, 'collection_title'),
        movieSlug: contextString(operation, 'movie_slug'),
        movieTitle: contextString(operation, 'movie_title'),
        movieExtraType: contextString(operation, 'movie_extra_type'),
        localMediaProfileName: contextString(operation, 'local_media_profile_name'),
        preferredFormat: contextString(operation, 'preferred_format'),
        downloadedPublishStatus: null,
        latestTaskStatus: null,
        latestTaskError: null,
        latestTaskIsRedownload: null,
        latestTaskStartedAt: null,
        latestTaskFinishedAt: null,
    }
}

type MediaDownloadScope =
    | {kind: 'library'}
    | {kind: 'episode'; slug?: string}
    | {kind: 'movie'; slug?: string}
    | {kind: 'video'; id?: number}

function mediaDownloadScopeKey(scope: MediaDownloadScope) {
    switch (scope.kind) {
        case 'episode':
            return ['episodeDownloads', scope.slug] as const
        case 'movie':
            return ['movieDownloads', scope.slug] as const
        case 'video':
            return ['videoDownloads', scope.id] as const
        case 'library':
            return ['mediaDownloadsView', 'library'] as const
    }
}

function mediaDownloadScopeUrl(scope: MediaDownloadScope) {
    const base = `${apiUrl()}/media-downloads/as-view`
    if (scope.kind === 'library') return `${base}?type=movie&type=video`

    const params = new URLSearchParams()
    if (scope.kind === 'episode' && scope.slug) params.set('episode_slug', scope.slug)
    if (scope.kind === 'movie' && scope.slug) params.set('movie_slug', scope.slug)
    if (scope.kind === 'video' && scope.id !== undefined) params.set('video_id', String(scope.id))
    return `${base}?${params}`
}

function operationMatchesMediaDownloadScope(
    operation: TaskOperationRead,
    scope: MediaDownloadScope,
) {
    if (scope.kind === 'library') {
        const mediaType = contextString(operation, 'media_type')
        return mediaType === 'movie' || mediaType === 'video'
    }
    if (scope.kind === 'video') {
        return scope.id !== undefined
            && contextString(operation, 'media_type') === 'video'
            && contextNumber(operation, 'media_item_id') === scope.id
    }
    if (!scope.slug) return false
    if (scope.kind === 'episode') return contextString(operation, 'episode_slug') === scope.slug
    return contextString(operation, 'movie_slug') === scope.slug
}

/** Stored downloads with the live state of their operations, and the downloads only an operation knows of yet. */
function presentDownloads(
    domain: readonly MediaDownloadDomainViewRead[] | undefined,
    operations: readonly TaskOperationRead[],
) {
    if (domain === undefined && operations.length === 0) return undefined

    const downloads = new Map<number, MediaDownloadDomainViewRead>()
    for (const download of domain ?? []) downloads.set(download.id, download)
    for (const operation of operations) {
        if (operation.kind !== 'media.download' || operation.resourceId == null) continue
        if (!downloads.has(operation.resourceId)) {
            const synthetic = syntheticDownload(operation)
            if (synthetic) downloads.set(synthetic.id, synthetic)
        }
    }

    return [...downloads.values()]
        .map((download) => presentDownload(
            download,
            operationForDownload(operations, download.id),
        ))
        .sort((left, right) => right.id - left.id)
}

function useMediaDownloadPresentation(scope: MediaDownloadScope) {
    const enabled = scope.kind === 'library'
        || (scope.kind === 'video' ? scope.id !== undefined : Boolean(scope.slug))
    const domainQuery = useQuery({
        queryKey: mediaDownloadScopeKey(scope),
        enabled,
        queryFn: async ({signal}) => {
            const value = await fetchJSON<unknown[]>(
                mediaDownloadScopeUrl(scope),
                signal,
            )
            return MediaDownloadViewReadSchema.array().parse(value)
        },
        refetchOnMount: 'always',
    })
    const {data: pullData} = useFrontendPuller()
    const operations = (pullData?.operations ?? []).filter(
        (operation) => operationMatchesMediaDownloadScope(operation, scope),
    )

    const data = useMemo(() => presentDownloads(domainQuery.data, operations), [domainQuery.data, operations])

    return {
        ...domainQuery,
        data,
        hasDomainData: domainQuery.data !== undefined,
    }
}

export function useEpisodeDownloads(episodeSlug?: string) {
    return useMediaDownloadPresentation({kind: 'episode', slug: episodeSlug})
}

export function useMovieDownloads(movieSlug?: string) {
    return useMediaDownloadPresentation({kind: 'movie', slug: movieSlug})
}

export function useVideoDownloads(videoId?: number) {
    return useMediaDownloadPresentation({kind: 'video', id: videoId})
}

/**
 * The downloads of the episodes a collection page has loaded, one request per page of episodes,
 * so a show with thousands of episodes never loads all of their downloads at once.
 */
export function useCollectionEpisodeDownloads(
    collectionSlug: string | undefined,
    episodePages: readonly (readonly number[])[],
) {
    const domain = useQueries({
        queries: episodePages.map((episodeIds) => ({
            queryKey: ['collectionDownloads', collectionSlug, 'episodes', episodeIds] as const,
            enabled: !!collectionSlug && episodeIds.length > 0,
            queryFn: async ({signal}: {signal: AbortSignal}) => {
                const params = new URLSearchParams({collection_slug: collectionSlug!})
                for (const id of episodeIds) params.append('episode_id', String(id))
                const value = await fetchJSON<unknown[]>(`${apiUrl()}/media-downloads/as-view?${params}`, signal)
                return MediaDownloadViewReadSchema.array().parse(value)
            },
            refetchOnMount: 'always' as const,
        })),
        combine: (results) => ({
            data: results.some((result) => result.data !== undefined)
                ? results.flatMap((result) => result.data ?? [])
                : undefined,
            isLoading: results.some((result) => result.isLoading),
            error: results.find((result) => result.error)?.error ?? null,
        }),
    })
    const loadedEpisodeIds = useMemo(() => new Set(episodePages.flat()), [episodePages])
    const {data: pullData} = useFrontendPuller()
    const operations = (pullData?.operations ?? []).filter((operation) => (
        contextString(operation, 'collection_slug') === collectionSlug
        && loadedEpisodeIds.has(contextNumber(operation, 'media_item_id') ?? -1)
    ))
    const data = useMemo(() => presentDownloads(domain.data, operations), [domain.data, operations])
    return {...domain, data}
}

/** The Local Media Profiles holding downloads of a collection's episodes. */
export function useCollectionDownloadedLocalMediaProfiles(collectionSlug?: string) {
    return useQuery({
        queryKey: ['collectionDownloads', collectionSlug, 'localMediaProfiles'] as const,
        enabled: !!collectionSlug,
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/media-downloads/as-view/local-media-profiles?${new URLSearchParams({collection_slug: collectionSlug!})}`,
            DownloadedLocalMediaProfileSchema.array(),
            signal,
        ),
        refetchOnMount: 'always',
    })
}

/** The downloads of the Library's movies and videos. */
export function useLibraryDownloads() {
    return useMediaDownloadPresentation({kind: 'library'})
}


export type MediaDownloadCollectionOrder = 'workflow' | 'recent'

export type MediaDownloadCollectionQuery = {
    statuses?: readonly string[]
    order?: MediaDownloadCollectionOrder
    initialCount?: number
    batchSize?: number
    enabled?: boolean
}

const MEDIA_DOWNLOAD_COLLECTION_PREFIX = ['mediaDownloads'] as const

const ACTIVE_OR_QUEUED_DOWNLOAD_STATUSES = new Set([
    'pending', 'downloading', 'preparing', 'waiting', 'canceling', 'local_processing',
])

function mediaDownloadStatusFilterContains(
    source: unknown,
    target: readonly string[],
): boolean {
    if (source === null) return true
    if (!Array.isArray(source)) return false
    const sourceStatuses = new Set(
        source.filter((value): value is string => typeof value === 'string'),
    )
    return target.every((status) => sourceStatuses.has(status))
}

export function deriveMediaDownloadCollectionPlaceholder(
    queryClient: QueryClient,
    {
        statuses,
        order,
        initialCount,
        operations = [],
    }: {
        statuses: readonly string[] | undefined
        order: MediaDownloadCollectionOrder
        initialCount: number
        operations?: TaskOperationRead[]
    },
): InfiniteData<
    LazyCollectionPage<MediaDownloadDomainViewRead>,
    LazyCollectionPageRequest
> | undefined {
    if (statuses === undefined) return undefined

    const targetStatuses = [...new Set(statuses)].sort()
    const targetStatusSet = new Set(targetStatuses)
    const candidates = queryClient.getQueryCache().findAll({
        queryKey: [...MEDIA_DOWNLOAD_COLLECTION_PREFIX, 'list'],
    })

    let best: {
        data: InfiniteData<
            LazyCollectionPage<MediaDownloadDomainViewRead>,
            LazyCollectionPageRequest
        >
        matchCount: number
        updatedAt: number
    } | undefined

    for (const query of candidates) {
        const key = query.queryKey
        if (
            key[0] !== MEDIA_DOWNLOAD_COLLECTION_PREFIX[0]
            || key[1] !== 'list'
            || key[3] !== order
            || !mediaDownloadStatusFilterContains(key[2], targetStatuses)
        ) {
            continue
        }

        const sourceStatuses = key[2]
        if (
            Array.isArray(sourceStatuses)
            && sourceStatuses.length === targetStatuses.length
            && targetStatuses.every((status, index) => sourceStatuses[index] === status)
        ) {
            continue
        }

        const source = query.state.data as InfiniteData<
            LazyCollectionPage<MediaDownloadDomainViewRead>,
            LazyCollectionPageRequest
        > | undefined
        if (!source?.pages.length) continue

        const contiguous = contiguousLazyCollectionItems(source.pages)
        if (!contiguous) continue

        const firstPage = source.pages[0]
        const facets = firstPage.facets
        const targetTotal = facets
            ? targetStatuses.reduce((total, status) => total + (facets[status] ?? 0), 0)
            : contiguous.complete
                ? undefined
                : null
        if (targetTotal === null) continue

        const byId = new Map<number, MediaDownloadDomainViewRead>()
        for (const download of contiguous.items) byId.set(download.id, download)

        const matching = [...byId.values()]
            .map((download) => ({
                download,
                presented: presentDownload(
                    download,
                    operationForDownload(operations, download.id),
                ),
            }))
            .filter(({presented}) => targetStatusSet.has(String(presented.downloadStatus)))

        const total = targetTotal ?? matching.length
        const items = matching.slice(0, Math.min(initialCount, total))
            .map(({download}) => download)

        if (items.length === 0 && total > 0) continue

        const placeholder: InfiniteData<
            LazyCollectionPage<MediaDownloadDomainViewRead>,
            LazyCollectionPageRequest
        > = {
            pages: [{
                items,
                total,
                limit: initialCount,
                nextCursor: null,
                previousCursor: null,
                revision: firstPage.revision,
                facets: firstPage.facets,
                // Bulk-action counts depend on the exact filtered collection and
                // are intentionally left for the authoritative backend response.
                actions: {},
            }],
            pageParams: [{cursor: null, limit: initialCount}],
        }

        const score = items.length
        if (
            best === undefined
            || score > best.matchCount
            || (score === best.matchCount && query.state.dataUpdatedAt > best.updatedAt)
        ) {
            best = {
                data: placeholder,
                matchCount: score,
                updatedAt: query.state.dataUpdatedAt,
            }
        }
    }

    return best?.data
}

export function useMediaDownloadsCollection({
    statuses,
    order = 'workflow',
    initialCount = 50,
    batchSize = 50,
    enabled: wanted = true,
}: MediaDownloadCollectionQuery = {}) {
    const enabled = wanted && can('managed_downloads')
    const normalizedStatuses = useMemo(
        () => downloadStatusesForApi(statuses),
        [statuses],
    )
    const {data: pullData} = useFrontendPuller()
    const operations = (pullData?.operations ?? []).filter(
        (operation) => operation.kind === 'media.download',
    )
    const queryClient = useQueryClient()
    const lastActiveOrderSignature = useRef<string | null>(null)
    const activeOrderSignature = operations
        .filter((operation) => ACTIVE_OPERATION_STATUSES.has(operation.status))
        .map((operation) => `${operation.id}:${operation.status}:${operation.startedAt ?? ''}`)
        .sort()
        .join('|')

    // With local reordering disabled, fetch authoritative backend positions
    // when operations enter/leave the active queue. Progress-only pulls do
    // not change this signature and should not trigger an extra page request.
    useEffect(() => {
        if (
            !enabled || !pullData
            || (
                normalizedStatuses !== undefined
                && !normalizedStatuses.some((status) => ACTIVE_OR_QUEUED_DOWNLOAD_STATUSES.has(status))
            )
        ) return
        if (lastActiveOrderSignature.current === null) {
            lastActiveOrderSignature.current = activeOrderSignature
            return
        }
        if (lastActiveOrderSignature.current === activeOrderSignature) return
        lastActiveOrderSignature.current = activeOrderSignature
        void queryClient.invalidateQueries({
            queryKey: lazyCollectionQueryKey(
                MEDIA_DOWNLOAD_COLLECTION_PREFIX,
                [normalizedStatuses ?? null, order],
                initialCount,
                batchSize,
            ),
            exact: true,
            refetchType: 'active',
        })
    }, [
        activeOrderSignature, enabled, pullData, queryClient,
        normalizedStatuses, order, initialCount, batchSize,
    ])

    const collection = useLazyCollection<MediaDownloadDomainViewRead>({
        collectionPrefix: MEDIA_DOWNLOAD_COLLECTION_PREFIX,
        queryKey: [normalizedStatuses ?? null, order] as const,
        initialCount,
        batchSize,
        enabled,
        // Refetch cached filter variants when selected while keeping their rows visible.
        // This leaves TanStack Query's normal sequential infinite-page refresh intact.
        staleTime: 0,
        derivePlaceholderData: (queryClient) => deriveMediaDownloadCollectionPlaceholder(
            queryClient,
            {
                statuses: normalizedStatuses,
                order,
                initialCount,
                operations,
            },
        ),
        fetchPage: async ({cursor, limit}, signal) => {
            const params = new URLSearchParams({
                order,
                limit: String(limit),
            })
            if (cursor) params.set('cursor', cursor)
            for (const status of normalizedStatuses ?? []) params.append('status', status)
            return MediaDownloadPageReadSchema.parse(await fetchJSON<unknown>(
                `${apiUrl()}/media-downloads/as-view/page?${params}`,
                signal,
            ))
        },
    })

    const data = useMemo(() => {
        const downloads = new Map<number, MediaDownloadDomainViewRead>()
        for (const download of collection.items) downloads.set(download.id, download)

        const presented = [...downloads.values()]
            .map((download) => presentDownload(
                download,
                operationForDownload(operations, download.id),
            ))
            .filter((download) => (
                normalizedStatuses === undefined
                || normalizedStatuses.includes(String(download.downloadStatus))
            ))
        return presented
    }, [collection.items, normalizedStatuses, operations])

    return {
        ...collection,
        data,
    }
}

export function applyMediaDownloadQueuePositions(
    queryClient: QueryClient,
    positions: Record<number, number>,
) {
    updateLazyCollectionEntities<MediaDownloadDomainViewRead>(
        queryClient,
        MEDIA_DOWNLOAD_COLLECTION_PREFIX,
        (download) => {
            const queuePosition = positions[download.id] ?? null
            if ((download.queuePosition ?? null) === queuePosition) return download
            return {...download, queuePosition}
        },
    )
}

function libraryPreferencesQueryOptions() {
    return {
        queryKey: ['libraryPreferences'] as const,
        queryFn: ({signal}: {signal: AbortSignal}) => fetchParsed(
            `${apiUrl()}/library/preferences`,
            LibraryPreferencesSchema,
            signal,
        ),
        staleTime: Infinity,
    }
}

/** How the signed-in user lists the Library. */
export function useLibraryPreferences() {
    return useQuery({
        ...libraryPreferencesQueryOptions(),
        enabled: can('library'),
    })
}

/** Remember how the signed-in user lists collections; only what is given changes, and the page shows it right away. */
export function useSaveLibraryPreferences() {
    const qc = useQueryClient()
    const {queryKey} = libraryPreferencesQueryOptions()
    return useMutation({
        mutationFn: (preferences: Partial<Omit<LibraryPreferences, 'saved'>>) => apiJson(
            '/library/preferences', LibraryPreferencesSchema.parse, {method: 'PUT', json: preferences},
        ),
        onMutate: (preferences) => {
            const previous = qc.getQueryData<LibraryPreferences>(queryKey)
            if (previous) qc.setQueryData<LibraryPreferences>(queryKey, {...previous, ...preferences})
            return {previous}
        },
        onError: (_error, _preferences, context) => {
            if (context?.previous) qc.setQueryData(queryKey, context.previous)
        },
        onSuccess: (saved) => qc.setQueryData(queryKey, saved),
    })
}

// Prefetch core data to warm the cache on app start
/** Warm the lists the pages share, only the ones the signed-in person may read. */
export function prefetchCoreData(qc: QueryClient) {
    const library = can('library')
    if (library) void qc
        .prefetchQuery(collectionsQueryOptions())
        .then(() => {
            const collections = qc.getQueryData<CollectionRead[]>(collectionsQueryOptions().queryKey)
            if (collections) saveCollectionsToStorage(collections)
        })
    if (library) void qc.prefetchQuery(libraryCountsQueryOptions())
    if (library) void qc.prefetchQuery(libraryPreferencesQueryOptions())
    if (library) void qc.prefetchQuery({
        queryKey: ['movies'],
        queryFn: ({signal}) => fetchParsed(
            `${apiUrl()}/movies`,
            MovieReadSchema.array(),
            signal,
        ),
    })
    if (profileListsReadable('local_media_profiles')) void qc
        .prefetchQuery({
            queryKey: ['localMediaProfiles'],
            queryFn: ({signal}) => fetchParsed(
                `${apiUrl()}/local-media-profiles`,
                LocalMediaProfileReadSchema.array(),
                signal,
            ),
        })
        .then(() => {
            const profiles = qc.getQueryData<LocalMediaProfileRead[]>(['localMediaProfiles'])
            if (profiles) saveProfilesToStorage(profiles)
        })
}
