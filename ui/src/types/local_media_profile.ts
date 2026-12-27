import {createSelectRegistry, SelectRegistry} from "../utils/selectRegistry";
import {useMemo} from "react";
import type {LocalMediaProfileRead} from "./schemas/local_media_profile";
import type {LocalMediaProfileSiteRead, LocalMediaProfileSitesRead, LocalMediaProfileSubtitleMode} from "./schemas/local_media_profile_base";
import type {DownloadOptions} from "./schemas/source";
import {newProfileScope, profileScopesFor} from "../lib/collectionWords";


export const PreferredFormatReg = createSelectRegistry("PreferredFormat", {
  'format_360p': { label: "360p", help: "Up to 360p" },
  'format_480p': { label: "480p", help: "Up to 480p" },
  'format_720p':   { label: "720p",   help: "Download a 720p video" },
  'format_1080p':   { label: "1080p",   help: "Download an 1080p video" },
  'format_1440p': { label: "1440p", help: "Up to 1440p" },
  'format_4k':   { label: "4K",   help: "Download a 4k video" },
  'format_8k': { label: "8K", help: "Up to 8K" },
  'format_hls': { label: "HLS (up to 1080p)", help: "Download an adaptive HLS video package with every resolution up to 1080p" },
  'format_audio_only':   { label: "Audio Only",   help: "Download audio only" },
});

/** A profile's format as an action's choice of Local Media Profiles shows it beside its name. */
export function preferredFormatLabel(value?: string | null) {
  if (!value) return 'Unknown'
  const label = PreferredFormatReg.getLabelLoose(value)
  return label === 'Audio Only' ? 'Audio' : label
}

export const VideoPreferredFormatReg = createSelectRegistry("VideoPreferredFormat", {
  'format_360p': { label: "360p" },
  'format_480p': { label: "480p" },
  'format_720p': { label: "720p" },
  'format_1080p': { label: "1080p" },
  'format_1440p': { label: "1440p" },
  'format_4k': { label: "4K" },
  'format_8k': { label: "8K" },
  'format_audio_only': { label: "Audio Only", help: "Download audio only" },
});

export const LocalMediaProfileTypeReg = createSelectRegistry("LocalMediaProfileType", {
  'collection': { label: "Collection", help: "Store the episodes of podcasts and series, and the tracks or music videos of music" },
  'video': { label: "Video", help: "Store single videos and movies added on their own" },
});

export const CollectionLocalMediaProfileScopeReg = createSelectRegistry("CollectionLocalMediaProfileScope", {
  'podcast-and-series': { label: "Podcasts and Series", help: "Offer this profile for both Podcasts and Series" },
  'podcast': { label: "Podcasts", help: "Offer this profile only for Podcasts" },
  'series': { label: "Series", help: "Offer this profile only for Series" },
  'music': { label: "Music", help: "Music collections: as tagged audio tracks when it downloads audio only, and as music videos when it downloads video" },
});

/** What a Video profile is offered for: single videos, movies with their extras, or both. */
export const VideoLocalMediaProfileScopeReg = createSelectRegistry("VideoLocalMediaProfileScope", {
  'both': { label: "Videos and movies", help: "Offer this profile for both single videos and movies" },
  'videos': { label: "Videos", help: "Offer this profile only for single videos" },
  'movies': { label: "Movies", help: "Offer this profile only for movies and their extras" },
});

/** What each episode's NFO file and embedded metadata call it. */
export const EpisodeNfoReg = createSelectRegistry("EpisodeNfo", {
  'episode': { label: "Episodes of a show", help: "Show, season and episode number, for a TV Shows library" },
  'music_video': { label: "Music videos", help: "The artist and title, for a Music Videos library" },
});

export const FilenameRestrictionModeReg = createSelectRegistry("FilenameRestrictionMode", {
  'unrestricted': { label: "Minimal restrictions" },
  'windows': { label: "Windows-compatible filenames" },
  'restricted': { label: "Restricted filenames" },
});

/** The filename mode a profile names its files in: its own, or the one in Settings when it follows System. */
export function effectiveFilenameMode(mode: string | undefined, systemMode: string | undefined): string | undefined {
  return mode === 'system' ? systemMode : mode
}

export type LocalMediaProfileType = 'collection' | 'video'
/** The API collection that creates, updates and deletes profiles of one type. */
export function localMediaProfileEndpoint(type: LocalMediaProfileType | string): string {
    return `${type}-local-media-profiles`
}

export type CollectionLocalMediaProfileScope = (typeof CollectionLocalMediaProfileScopeReg)["values"][number]
export type CollectionLocalMediaProfileContext = 'podcast' | 'series' | 'music'
export function isCollectionContext(value: string | null | undefined): value is CollectionLocalMediaProfileContext {
    return value === 'podcast' || value === 'series' || value === 'music'
}
export type VideoLocalMediaProfileScope = (typeof VideoLocalMediaProfileScopeReg)["values"][number]

/** What a Collection profile keeps of a Music collection: tracks, tagged for music players, when it downloads audio
 *  only, and music videos when it downloads video. Other profiles keep neither. */
export type MusicKind = 'tracks' | 'music_videos' | null
export function musicKind(collectionScope: string | null | undefined, preferredFormat: string | null | undefined): MusicKind {
    if (collectionScope !== 'music') return null
    return preferredFormat === 'format_audio_only' ? 'tracks' : 'music_videos'
}

/** Whether a profile keeps the tracks of Music collections: a profile for Music that downloads audio only. */
export function keepsTracks(profile: {collectionScope?: string | null, preferredFormat?: string | null} | null | undefined): boolean {
    return musicKind(profile?.collectionScope, profile?.preferredFormat) === 'tracks'
}

/** Whether a Video profile is offered for single videos or for movies. */
export function videoProfileKeeps(profile: {videoScope?: string | null}, kind: 'videos' | 'movies'): boolean {
    return (profile.videoScope ?? 'both') === 'both' || profile.videoScope === kind
}

export function defaultSubtitleModeForProfile(
    type: LocalMediaProfileType,
    collectionScope: CollectionLocalMediaProfileScope = 'podcast-and-series',
    preferredFormat?: string | null,
): LocalMediaProfileSubtitleMode {
    // New Video profiles start without subtitles; they can be turned on like any other profile.
    if (type === 'video') return 'no_subtitles'
    return collectionScope === 'podcast' || musicKind(collectionScope, preferredFormat) === 'tracks' ? 'no_subtitles' : 'sidecar'
}

/** Collection profiles store the episodes of collections. */
export function isCollectionProfileType(type: LocalMediaProfileType | string | undefined): boolean {
    return type === 'collection'
}

export function isCollectionLocalMediaProfileAvailableFor(
    profile: LocalMediaProfileRead,
    collectionType: string | null | undefined,
): boolean {
    if (!isCollectionProfileType(profile.type)) return false
    if (!isCollectionContext(collectionType)) return true
    return profileScopesFor(collectionType).includes(String(profile.collectionScope ?? 'podcast-and-series'))
}

/**
 * Whether a profile's chosen creators and collections let it be offered for a collection: always, unless it is limited
 * to its chosen ones. A collection that is not added yet only fits by the creator it joins.
 */
export function isLocalMediaProfileChosenFor(
    profile: LocalMediaProfileRead,
    collection: {id?: number | null, creatorId?: number | null} | null | undefined,
): boolean {
    if (profile.type !== 'collection' || !profile.limitedToChosen || !collection) return true
    return (collection.id != null && profile.collectionIds.includes(collection.id))
        || (collection.creatorId != null && profile.creatorIds.includes(collection.creatorId))
}

/** What a new Local Media Profile has to fit: a collection of a type, or a video or movie, on a Site. */
export type LocalMediaProfileFit = {
    collectionType?: string | null
    video?: 'videos' | 'movies'
    siteKey?: string | null
    /** The download format asked for, such as the one a Stream Profile streams. */
    format?: string | null
    /** The page to go back to once the profile is created or the form is cancelled, such as the Download Profile
     *  form the user came from. The new profile's id is added to it as ``localMediaProfile``. */
    returnTo?: string
    /** The name of what the link comes from, such as the collection's title, which the form's notes name. */
    from?: string | null
    /** The collection the link is on, whose episodes the form shows as its examples. */
    collectionId?: number
}

/** A page of VODLoft to return to, from a link: a path on this site, never another site. */
export function safeReturnPath(value: string | null | undefined): string | undefined {
    return value && value.startsWith('/') && !value.startsWith('//') ? value : undefined
}

/** Where to add a Local Media Profile that fits a collection, a video or a movie: a Collection profile for a
 *  collection, and a Video profile for a video or movie. The rest starts as broad as it can, for every Site, for both
 *  podcasts and series, and for both videos and movies. */
export function addLocalMediaProfilePath({collectionType, video, siteKey, format, returnTo, from, collectionId}: LocalMediaProfileFit = {}): string {
    const params = new URLSearchParams()
    if (collectionType === undefined) {
        params.set('type', 'video')
        if (video) params.set('for', video)
    }
    else {
        params.set('type', 'collection')
        if (isCollectionContext(collectionType)) params.set('for', newProfileScope(collectionType))
    }
    if (siteKey) params.set('site', siteKey)
    if (format) params.set('format', format)
    if (returnTo) params.set('returnTo', returnTo)
    if (from) params.set('from', from)
    if (collectionId !== undefined) params.set('collection', String(collectionId))
    return `/add-local-media-profile?${params}`
}

/** Every Site whose media a Local Media Profile of this type can store. */
export function sitesForLocalMediaProfileType(
    sites: LocalMediaProfileSitesRead | undefined,
    type: LocalMediaProfileType,
): LocalMediaProfileSiteRead[] {
    return (sites?.sites ?? []).filter((site) => site.profileTypes.includes(type))
}

/** The profile's Sites that offer something, and whether Sites still to come do too. */
export function profileSitesOffering(
    sites: LocalMediaProfileSitesRead | undefined,
    type: LocalMediaProfileType,
    siteKeys: readonly string[] | null | undefined,
    includeUpcomingSites: boolean | undefined,
    offers: (options: DownloadOptions) => boolean,
): {sites: LocalMediaProfileSiteRead[], upcoming: boolean} {
    return {
        sites: sitesForLocalMediaProfileType(sites, type)
            .filter((site) => (siteKeys == null || siteKeys.includes(site.key)) && offers(site.downloadOptions)),
        upcoming: !!sites && (siteKeys == null || !!includeUpcomingSites) && takesUpcomingSites(sites, type)
            && offers(sites.upcomingDownloadOptions),
    }
}

/** The profile's Sites that have a setting only some Sites show, such as sponsorblock, and whether Sites still to
 * come have it. */
export function profileSitesWithSetting(
    sites: LocalMediaProfileSitesRead | undefined,
    type: LocalMediaProfileType,
    siteKeys: readonly string[] | null | undefined,
    includeUpcomingSites: boolean | undefined,
    setting: string,
): {sites: LocalMediaProfileSiteRead[], upcoming: boolean} {
    return {
        sites: sitesForLocalMediaProfileType(sites, type)
            .filter((site) => (siteKeys == null || siteKeys.includes(site.key)) && site.settings.includes(setting)),
        upcoming: !!sites && (siteKeys == null || !!includeUpcomingSites) && takesUpcomingSites(sites, type)
            && sites.upcomingSettings.includes(setting),
    }
}

/** Names the Sites, as in "NPO Start, YouTube and upcoming sites". */
export function siteNames({sites, upcoming}: {sites: readonly {name: string}[], upcoming: boolean}): string {
    const names = [...sites.map((site) => site.name), ...(upcoming ? ['upcoming sites'] : [])]
    return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}` : (names[0] ?? '')
}

/** Whether the form says which Sites a setting is for. With only one Site a profile of this type can be for, every
 * setting is for that Site, so notes such as "Applies to YouTube." are left out. */
export function namesProfileSites(sites: LocalMediaProfileSitesRead | undefined, type: LocalMediaProfileType): boolean {
    return sitesForLocalMediaProfileType(sites, type).length > 1
}

/** "Applies to NPO Start, YouTube and upcoming sites.", or nothing when the form names no Sites. */
export function appliesToSites(
    sites: LocalMediaProfileSitesRead | undefined,
    type: LocalMediaProfileType,
    which: {sites: readonly {name: string}[], upcoming: boolean},
): string {
    const names = namesProfileSites(sites, type) ? siteNames(which) : ''
    return names ? `Applies to ${names}.` : ''
}

/** Whether a profile of this type can get media from Sites VODLoft has not seen yet. */
export function takesUpcomingSites(sites: LocalMediaProfileSitesRead | undefined, type: LocalMediaProfileType): boolean {
    return !!sites?.upcomingProfileTypes.includes(type)
}

/** The resolution each video format downloads up to. */
export const FORMAT_HEIGHTS: Record<string, number> = {
    format_360p: 360, format_480p: 480, format_720p: 720, format_1080p: 1080,
    format_1440p: 1440, format_4k: 2160, format_8k: 4320,
}

/** Everything that at least one of these offers. */
export function combinedDownloadOptions(options: readonly DownloadOptions[]): DownloadOptions {
    return {
        videoHeights: [...new Set(options.flatMap((option) => option.videoHeights))].sort((a, b) => a - b),
        audioOnly: options.some((option) => option.audioOnly),
        hlsBundle: options.some((option) => option.hlsBundle),
        hlsHeights: [...new Set(options.flatMap((option) => option.hlsHeights))].sort((a, b) => a - b),
        subtitles: options.some((option) => option.subtitles),
        qualityChoices: options.some((option) => option.qualityChoices),
        infoFile: options.some((option) => option.infoFile),
    }
}

/** What a profile can download: everything one of the Sites it is offered for can. */
export function profileDownloadOptions(
    sites: LocalMediaProfileSitesRead | undefined,
    type: LocalMediaProfileType,
    siteKeys: readonly string[] | null | undefined,
    includeUpcomingSites: boolean | undefined,
): DownloadOptions | undefined {
    if (!sites) return undefined
    const offered = sitesForLocalMediaProfileType(sites, type)
        .filter((site) => siteKeys == null || siteKeys.includes(site.key))
        .map((site) => site.downloadOptions)
    if ((siteKeys == null || includeUpcomingSites) && takesUpcomingSites(sites, type)) offered.push(sites.upcomingDownloadOptions)
    return combinedDownloadOptions(offered)
}

export function offersFormat(options: DownloadOptions, format: string): boolean {
    if (format === 'format_hls') return options.hlsBundle
    if (format === 'format_audio_only') return options.audioOnly
    return options.videoHeights.includes(FORMAT_HEIGHTS[format])
}

/** The offered video format nearest to this one: the highest below it, or the lowest there is. */
export function nearestVideoFormat(options: DownloadOptions, format: string): string | undefined {
    const wanted = format === 'format_hls' || format === 'format_audio_only' ? 1080 : FORMAT_HEIGHTS[format]
    const fitting = options.videoHeights.filter((height) => height <= wanted)
    const height = fitting.length ? Math.max(...fitting) : Math.min(...options.videoHeights)
    return Object.keys(FORMAT_HEIGHTS).find((key) => FORMAT_HEIGHTS[key] === height)
}

/**
 * Whether a profile is offered for media from a Site. A Site VODLoft has not seen yet is offered every profile
 * that includes upcoming Sites; media whose Site is not known yet is offered every profile.
 */
export function isLocalMediaProfileAvailableForSite(
    profile: Pick<LocalMediaProfileRead, 'siteKeys' | 'includeUpcomingSites'>,
    siteKey: string | null | undefined,
    knownSiteKeys?: readonly string[],
): boolean {
    if (!siteKey || profile.siteKeys.includes(siteKey)) return true
    return profile.includeUpcomingSites && !!knownSiteKeys && !knownSiteKeys.includes(siteKey)
}

/** Build a select registry for Local Media Profiles from an array (no memoization). */
export function buildLocalMediaProfileSelectRegistry(
    mediaProfiles: readonly LocalMediaProfileRead[] | undefined | null,
    type?: LocalMediaProfileType,
    collectionType?: CollectionLocalMediaProfileContext,
    siteKey?: string | null,
): SelectRegistry{
    const spec: Record<string, { label: string }> = {}
    const values: string[] = []
    if (Array.isArray(mediaProfiles)) {
        for (const p of mediaProfiles) {
            if (type && isCollectionProfileType(p.type) !== isCollectionProfileType(type)) continue
            if (isCollectionProfileType(type) && collectionType && !isCollectionLocalMediaProfileAvailableFor(p, collectionType)) continue
            if (!isLocalMediaProfileAvailableForSite(p, siteKey)) continue
            const id = (p as any).id
            const name = (p as any).name ?? String(id)
            if (typeof id === 'number') {
                const value = String(id)
                spec[value] = {label: String(name)}
                values.push(value)
            }
        }
    }
    return createSelectRegistry('LocalMediaProfile', spec, values)
}

/** React hook: memoized select registry for Local Media Profiles */
export function useLocalMediaProfileSelectRegistry(
    mediaProfiles: readonly LocalMediaProfileRead[] | undefined | null,
    type?: LocalMediaProfileType,
    collectionType?: CollectionLocalMediaProfileContext,
    siteKey?: string | null,
): SelectRegistry{
    return useMemo(
        (): SelectRegistry => buildLocalMediaProfileSelectRegistry(mediaProfiles, type, collectionType, siteKey),
        [mediaProfiles, type, collectionType, siteKey],
    )
}
