import {z} from 'zod'
import {createServerErrorMapper} from '../../utils/serverMessageMap'
import {ApiDateTimeSchema} from './datetime'


const CryptoFileSettingsSchema = z.object({
    secretKeyFile: z.string().nullable(),
    defaultSecretFile: z.string(),
})

const SessionSettingsSchema = z.object({
    ttlSeconds: z.number(),
})

const DailyWireAPISettingsSchema = z.object({
    middlewareApi: z.string(),
    streamApi: z.string(),
})

const MovieMetadataSettingsSchema = z.object({
    tmdbReadAccessToken: z.string(),
    tmdbReadAccessTokenConfigured: z.boolean(),
    tmdbApiBaseUrl: z.string(),
    language: z.string(),
    requestTimeoutSeconds: z.number(),
    maxRetries: z.number(),
})

const OAuthSettingsSchema = z.object({
    issuer: z.string(),
    audience: z.string(),
    clientId: z.string(),
    scope: z.string(),
})

const TimeoutSettingsSchema = z.object({
    minFastRequestMs: z.number(),
    maxFastRequests: z.number(),
    minSlowRequestMs: z.number(),
})

const SchedulerSettingsSchema = z.object({
    enabled: z.boolean(),
    maxWorkers: z.number(),
    stalledTaskTimeoutMinutes: z.number(),
    defaultMaxRetries: z.number(),
    retryBackoffSeconds: z.number(),
})

const TrackNewEpisodeScheduleSchema = z.object({
    findEpisodesCronEnabled: z.boolean(),
    findEpisodesCron: z.string(),
    quickCheckCronEnabled: z.boolean(),
    quickCheckCron: z.string(),
    fullRescanCronEnabled: z.boolean(),
    fullRescanCron: z.string(),
    metadataRefreshIntervals: z.string(),
    upcomingAndLive: z.boolean(),
    pendingUpcomingMinutes: z.number(),
    pendingStartingMinutes: z.number(),
    pendingLiveMinutes: z.number(),
})

const EpisodeStatusTimingSchema = z.object({
    publishedFinalAfterMinutes: z.number(),
    dwProcessingMaxMinutes: z.number(),
})

export const FilenameRestrictionModeSchema = z.enum(['unrestricted', 'windows', 'restricted'])
export type FilenameRestrictionMode = z.infer<typeof FilenameRestrictionModeSchema>
export const DownloadModeSchema = z.enum(['direct', 'temporary'])
export type DownloadMode = z.infer<typeof DownloadModeSchema>
export const FileChangesSchema = z.enum(['download_only', 'allow_retention', 'modify_files'])
export const ThumbnailModeSchema = z.enum(['no_thumbnail', 'embed', 'sidecar', 'embed_and_sidecar'])
export type ThumbnailMode = z.infer<typeof ThumbnailModeSchema>
export const MetadataModeSchema = z.enum(['no_metadata', 'embed', 'nfo', 'embed_and_nfo'])
export type MetadataMode = z.infer<typeof MetadataModeSchema>
export const SpeedLimitModeSchema = z.enum(['full', 'streaming', 'custom'])
export type SpeedLimitMode = z.infer<typeof SpeedLimitModeSchema>
export const CollectionArtworkFallbackFormatSchema = z.enum(['jpg', 'png'])
export type CollectionArtworkFallbackFormat = z.infer<typeof CollectionArtworkFallbackFormatSchema>

const TIME_OF_DAY = /^([01]\d|2[0-3]):[0-5]\d$/

const DownloadSettingsSchema = z.object({
    verifyDownloadsCronEnabled: z.boolean(),
    verifyDownloadsCron: z.string(),
    maxConcurrentDownloads: z.number(),
    maxDownloadAttempts: z.number(),
    episodeDownloadDelayMinutes: z.number(),
    dailyDownloadLimit: z.number(),
    ensureSafeDelay: z.boolean(),
    downloadTimeoutSeconds: z.number(),
    downloadRoot: z.string(),
    downloadMode: DownloadModeSchema,
    fileChanges: FileChangesSchema,
    thumbnailMode: ThumbnailModeSchema,
    metadataMode: MetadataModeSchema,
    downloadCollectionAssets: z.boolean(),
    collectionArtworkFallbackFormat: CollectionArtworkFallbackFormatSchema,
    temporaryDownloadRoot: z.string(),
    streamCacheRoot: z.string(),
    quickDownloadRoot: z.string(),
    thumbnailRoot: z.string(),
    lockRoot: z.string(),
    streamCacheRetentionSeconds: z.number(),
    filenameRestrictionMode: FilenameRestrictionModeSchema,
    remuxVideoToMp4: z.boolean(),
    ffmpegPath: z.string(),
    speedLimitMode: SpeedLimitModeSchema,
    speedLimitMbps: z.number(),
    pauseAtNight: z.boolean(),
    pauseStart: z.string(),
    pauseEnd: z.string(),
})

export const FilesystemStorageKindSchema = z.enum(['local', 'remote', 'shared_or_virtual', 'unknown'])
export type FilesystemStorageKind = z.infer<typeof FilesystemStorageKindSchema>

const FilesystemInspectionSchema = z.object({
    path: z.string(),
    mountPoint: z.string().nullable(),
    filesystemType: z.string().nullable(),
    storageKind: FilesystemStorageKindSchema,
})

const DownloadStorageInspectionSchema = z.object({
    downloadRoot: FilesystemInspectionSchema,
    temporaryDownloadRoot: FilesystemInspectionSchema,
    sameFilesystem: z.boolean().nullable(),
})

const LogFileSettingsSchema = z.object({
    enabled: z.boolean(),
    maxMegabytes: z.number(),
    keptFiles: z.number(),
})

const YouTubeApiSettingsSchema = z.object({
    dailyQuota: z.number(),
    checksQuota: z.number(),
    searchQuota: z.number(),
    usageLogEnabled: z.boolean(),
    usageLogMaxLines: z.number(),
})

const CollectionHealthSettingsSchema = z.object({
    checkCronEnabled: z.boolean(),
    checkCron: z.string(),
})

const FileWatcherSettingsSchema = z.object({
    enabled: z.boolean(),
    scanCronEnabled: z.boolean(),
    scanCron: z.string(),
    verifyFileSize: z.boolean(),
})

export const QuickDownloadSettingsSchema = z.object({
    defaultKind: z.enum(['video', 'audio']),
    defaultQuality: z.enum(['best', '2160p', '1440p', '1080p', '720p', '480p']),
    defaultContainer: z.enum(['mp4', 'mkv']),
    defaultCodec: z.enum(['auto', 'h264', 'h265', 'vp9', 'av1']),
    defaultAudioFormat: z.enum(['m4a', 'mp3']),
    defaultMp3Bitrate: z.number(),
    embedMetadata: z.boolean(),
    embedArtwork: z.boolean(),
    titlesFromDescription: z.boolean(),
    keepDownloadedMinutes: z.number(),
    keepUnclaimedHours: z.number(),
    keepFreeGigabytes: z.number(),
    keepHistory: z.boolean(),
    historyRetentionDays: z.number(),
    maxQuality: z.enum(['best', '2160p', '1440p', '1080p', '720p', '480p']),
    allowMp4: z.boolean(),
    allowMkv: z.boolean(),
    allowM4a: z.boolean(),
    allowMp3: z.boolean(),
    fixedCodec: z.enum(['auto', 'h264', 'h265', 'vp9', 'av1']),
    maxFileGigabytes: z.number(),
    maxDurationMinutes: z.number(),
    allowedSites: z.string(),
    blockedSites: z.string(),
    otherSites: z.boolean(),
    lockToDefaults: z.boolean(),
    allowCollections: z.boolean(),
    maxCollectionVideos: z.number(),
})
export type QuickDownloadSettings = z.infer<typeof QuickDownloadSettingsSchema>

/** A Site's value for a setting that follows the system default, even when the Site has a preset. */
export const SITE_SETTING_DEFAULT = 'default'
/** The metadata refresh a Site gives itself: none at all. */
export const SITE_REFRESH_OFF = 'off'

const UpgradeImprovementValues = ['resolution', 'sponsorblock', 'subtitles', 'codec', 'length'] as const
const UpgradeRepeatValues = ['once', 'twice', 'every'] as const
const AutoSubtitlesValues = ['never', 'fallback', 'always'] as const
const orDefault = <T extends z.ZodType>(schema: T) => z.union([z.literal(SITE_SETTING_DEFAULT), schema]).nullish()

export const LookupMinutesSchema = z.object({upcoming: z.number(), starting: z.number(), live: z.number()})
export type LookupMinutes = z.infer<typeof LookupMinutesSchema>

/**
 * One Site's own settings under siteSettings in config.yml. A setting left out (null) follows the Site's
 * preset, or else the system default; ``default`` follows the system default.
 */
const SiteSettingValuesSchema = z.object({
    metadataRefresh: z.string().nullish(),
    upcomingAndLive: orDefault(z.boolean()),
    lookupMinutes: orDefault(LookupMinutesSchema),
    downloadWithCountdown: z.boolean().nullish(),
    downloadDelayMinutes: orDefault(z.number()),
    dailyDownloadLimit: orDefault(z.number()),
    upgradeCheck: orDefault(z.boolean()),
    upgradeAfterDays: orDefault(z.number()),
    upgradeRepeat: orDefault(z.enum(UpgradeRepeatValues)),
    upgradeImprovements: orDefault(z.array(z.enum(UpgradeImprovementValues))),
    upgradeLengthMinutes: orDefault(z.number()),
    autoSubtitles: orDefault(z.enum(AutoSubtitlesValues)),
    sponsorblock: z.boolean().nullish(),
    sponsorblockSegments: z.record(z.string(), z.enum(['keep', 'chapter', 'cut'])).nullish(),
    chapters: z.boolean().nullish(),
})
export type SiteSettingValues = z.infer<typeof SiteSettingValuesSchema>
export type SiteSettingKey = keyof SiteSettingValues

/** What a new Download Profile starts with, for Sites that follow the system default. */
const DownloadProfileDefaultsSchema = z.object({
    upgradeCheck: z.boolean(),
    upgradeAfterDays: z.number(),
    upgradeRepeat: z.enum(UpgradeRepeatValues),
    upgradeImprovements: z.array(z.enum(UpgradeImprovementValues)),
    upgradeLengthMinutes: z.number(),
    autoSubtitles: z.enum(AutoSubtitlesValues),
})

export const SettingsValuesSchema = z.object({
    logLevel: z.enum(['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']),
    logFile: LogFileSettingsSchema,
    timezone: z.string(),
    crypto: CryptoFileSettingsSchema,
    loginSession: SessionSettingsSchema,
    dwApi: DailyWireAPISettingsSchema,
    movieMetadata: MovieMetadataSettingsSchema,
    dwOauth: OAuthSettingsSchema,
    dwTimeout: TimeoutSettingsSchema,
    scheduler: SchedulerSettingsSchema,
    newEpisodeSchedule: TrackNewEpisodeScheduleSchema,
    siteSettings: z.record(z.string(), SiteSettingValuesSchema),
    downloadProfileDefaults: DownloadProfileDefaultsSchema,
    episodeStatusTiming: EpisodeStatusTimingSchema,
    downloadSettings: DownloadSettingsSchema,
    youtubeApi: YouTubeApiSettingsSchema,
    fileWatcher: FileWatcherSettingsSchema,
    collectionHealth: CollectionHealthSettingsSchema,
    quickDownload: QuickDownloadSettingsSchema,
})
export type SettingsValues = z.infer<typeof SettingsValuesSchema>

const requiredNumber = () => z.number({error: 'A value is required.'})
/** Minutes between lookups of an upcoming or live episode. The sweep runs every two minutes, so none is shorter. */
export const pendingMinutes = (max: number) => requiredNumber()
    .int('Use whole minutes.')
    .min(2, 'Must be at least 2 minutes.')
    .max(max, `Must be at most ${max} minutes.`)
const cronExpression = z.string().refine((value) => {
    const fields = value.trim().split(/\s+/)
    return fields.length === 5 && fields.every((field) => field.length > 0 && !field.includes('_'))
}, 'Enter a complete five-part cron expression.')
/** Increasing offsets after publication, such as 30m,2h,24h; the backend checks the same rules. */
export const metadataRefreshIntervals = z.string().refine((value) => {
    const unitSeconds: Record<string, number> = {
        s: 1,
        m: 60,
        h: 60 * 60,
        d: 60 * 60 * 24,
    }
    const tokens = value.split(',').map((token) => token.trim().toLowerCase())
    if (tokens.length === 0 || tokens.some((token) => token.length === 0)) return false

    let previous = 0
    for (const token of tokens) {
        const match = /^([1-9]\d*)([smhd])$/.exec(token)
        if (!match) return false
        const seconds = Number(match[1]) * unitSeconds[match[2]]
        if (!Number.isFinite(seconds) || seconds <= previous) return false
        previous = seconds
    }
    return true
}, 'Use unique, increasing comma-separated offsets such as 5m,15m,30m,1h,3h,6h,24h.')

const wholeNumber = (min: number, max: number, unit: string) => requiredNumber()
    .int(`Use whole ${unit}.`)
    .min(min, `Must be at least ${min} ${unit}.`)
    .max(max, `Must be at most ${max} ${unit}.`)
const upgradeAfterDays = wholeNumber(1, 365, 'days')
const upgradeLengthMinutes = wholeNumber(1, 600, 'minutes')
const downloadDelayMinutes = wholeNumber(0, 7 * 24 * 60, 'minutes')
const dailyDownloadLimit = wholeNumber(0, 10000, 'downloads')

const SiteSettingValuesFormSchema = SiteSettingValuesSchema.extend({
    metadataRefresh: z.string().nullish().refine(
        (value) => value == null || value === SITE_SETTING_DEFAULT || value === SITE_REFRESH_OFF
            || metadataRefreshIntervals.safeParse(value).success,
        'Use unique, increasing comma-separated offsets such as 30m,2h,24h.',
    ),
    lookupMinutes: orDefault(z.object({
        upcoming: pendingMinutes(24 * 60),
        starting: pendingMinutes(60),
        live: pendingMinutes(60),
    })),
    downloadDelayMinutes: orDefault(downloadDelayMinutes),
    dailyDownloadLimit: orDefault(dailyDownloadLimit),
    upgradeAfterDays: orDefault(upgradeAfterDays),
    upgradeLengthMinutes: orDefault(upgradeLengthMinutes),
})

export const SettingsFormSchema = SettingsValuesSchema.extend({
    loginSession: SessionSettingsSchema.extend({
        ttlSeconds: requiredNumber().int().min(60, 'Must be at least 60 seconds.'),
    }),
    movieMetadata: MovieMetadataSettingsSchema.extend({
        requestTimeoutSeconds: requiredNumber().min(1, 'Must be at least 1 second.'),
        maxRetries: requiredNumber().int().min(0, 'Must be 0 or greater.').max(5, 'Must be 5 or less.'),
    }),
    dwTimeout: TimeoutSettingsSchema.extend({
        minFastRequestMs: requiredNumber().int().min(0, 'Must be 0 milliseconds or greater.'),
        maxFastRequests: requiredNumber().int().min(1, 'Must be at least 1.'),
        minSlowRequestMs: requiredNumber().int().min(0, 'Must be 0 milliseconds or greater.'),
    }),
    scheduler: SchedulerSettingsSchema.extend({
        maxWorkers: requiredNumber().int().min(1, 'Must be at least 1.'),
        stalledTaskTimeoutMinutes: requiredNumber().int().min(1, 'Must be at least 1 minute.'),
        defaultMaxRetries: requiredNumber().int().min(0, 'Must be 0 or greater.'),
        retryBackoffSeconds: requiredNumber().min(0, 'Must be 0 seconds or greater.'),
    }),
    newEpisodeSchedule: TrackNewEpisodeScheduleSchema.extend({
        findEpisodesCron: cronExpression,
        quickCheckCron: cronExpression,
        fullRescanCron: cronExpression,
        metadataRefreshIntervals,
        pendingUpcomingMinutes: pendingMinutes(24 * 60),
        pendingStartingMinutes: pendingMinutes(60),
        pendingLiveMinutes: pendingMinutes(60),
    }),
    siteSettings: z.record(z.string(), SiteSettingValuesFormSchema),
    downloadProfileDefaults: DownloadProfileDefaultsSchema.extend({upgradeAfterDays, upgradeLengthMinutes}),
    episodeStatusTiming: EpisodeStatusTimingSchema.extend({
        publishedFinalAfterMinutes: requiredNumber().int().min(0, 'Must be 0 minutes or greater.'),
        dwProcessingMaxMinutes: requiredNumber().int().min(0, 'Must be 0 minutes or greater.'),
    }),
    downloadSettings: DownloadSettingsSchema.extend({
        verifyDownloadsCron: cronExpression,
        maxConcurrentDownloads: requiredNumber().int().min(1, 'Must be at least 1.'),
        maxDownloadAttempts: requiredNumber().int().min(1, 'Must be at least 1.'),
        episodeDownloadDelayMinutes: requiredNumber().int().min(0, 'Must be 0 minutes or greater.'),
        dailyDownloadLimit: dailyDownloadLimit,
        downloadTimeoutSeconds: requiredNumber().int().min(1, 'Must be at least 1 second.'),
        downloadRoot: z.string().trim().min(1, 'A download root is required.'),
        temporaryDownloadRoot: z.string().trim().min(1, 'A temporary download folder is required.'),
        streamCacheRoot: z.string().trim().min(1, 'A Stream Video Cache folder is required.'),
        quickDownloadRoot: z.string().trim().min(1, 'A quick download folder is required.'),
        thumbnailRoot: z.string().trim().min(1, 'A thumbnail folder is required.'),
        lockRoot: z.string().trim().min(1, 'A lock folder is required.'),
        streamCacheRetentionSeconds: requiredNumber().int().min(1, 'Must be at least 1 second.'),
        speedLimitMbps: requiredNumber().gt(0, 'Must be more than 0 MB/s.').max(10000, 'Must be 10000 MB/s or less.'),
        pauseStart: z.string().regex(TIME_OF_DAY, 'Use a time like 01:00.'),
        pauseEnd: z.string().regex(TIME_OF_DAY, 'Use a time like 07:00.'),
    }),
    logFile: LogFileSettingsSchema.extend({
        maxMegabytes: requiredNumber().int().min(1, 'Must be at least 1 MB.'),
        keptFiles: requiredNumber().int().min(1, 'Must be at least 1.'),
    }),
    youtubeApi: YouTubeApiSettingsSchema.extend({
        dailyQuota: requiredNumber().int().min(1, 'Must be at least 1.'),
        checksQuota: requiredNumber().int().min(0, 'Must be 0 or greater.'),
        searchQuota: requiredNumber().int().min(0, 'Must be 0 or greater.'),
        usageLogMaxLines: requiredNumber().int().min(100, 'Must be at least 100 lines.'),
    }).refine(
        (value) => value.checksQuota + value.searchQuota <= value.dailyQuota,
        {message: 'Checks and search together cannot be more than the daily quota.', path: ['searchQuota']},
    ),
    fileWatcher: FileWatcherSettingsSchema.extend({
        scanCron: cronExpression,
    }),
    collectionHealth: CollectionHealthSettingsSchema.extend({
        checkCron: cronExpression,
    }),
    quickDownload: QuickDownloadSettingsSchema.extend({
        keepDownloadedMinutes: requiredNumber().int().min(0, 'Must be 0 minutes or greater.'),
        keepUnclaimedHours: requiredNumber().int().min(1, 'Must be at least 1 hour.'),
        keepFreeGigabytes: requiredNumber().min(0, 'Must be 0 GB or greater.'),
        historyRetentionDays: requiredNumber().int().min(1, 'Must be at least 1 day.'),
        maxFileGigabytes: requiredNumber().min(0, 'Must be 0 GB or greater.'),
        maxDurationMinutes: requiredNumber().int().min(0, 'Must be 0 minutes or greater.'),
        maxCollectionVideos: requiredNumber().int().min(0, 'Must be 0 or greater.'),
    }),
})

const WORKER_CRON_MINIMUM_MESSAGE = 'VODLoft runs a scheduled task at most every 2 minutes. Pick a cron that runs less often.'
const INVALID_CRON_MESSAGE = 'Enter a valid five-part cron expression.'

const CRON_SERVER_ERRORS = {
    cron_expression_invalid: INVALID_CRON_MESSAGE,
    worker_cron_interval_too_short: WORKER_CRON_MINIMUM_MESSAGE,
}

export const SettingsServerErrors = createServerErrorMapper({
    'values.newEpisodeSchedule.findEpisodesCron': CRON_SERVER_ERRORS,
    'values.newEpisodeSchedule.quickCheckCron': CRON_SERVER_ERRORS,
    'values.newEpisodeSchedule.fullRescanCron': CRON_SERVER_ERRORS,
    'values.downloadSettings.verifyDownloadsCron': CRON_SERVER_ERRORS,
    'values.fileWatcher.scanCron': CRON_SERVER_ERRORS,
    'values.collectionHealth.checkCron': CRON_SERVER_ERRORS,
})

export const SETTINGS_FIELD_PATHS = [
    'logLevel',
    'logFile.enabled',
    'logFile.maxMegabytes',
    'logFile.keptFiles',
    'timezone',
    'crypto.secretKeyFile',
    'crypto.defaultSecretFile',
    'loginSession.ttlSeconds',
    'dwApi.middlewareApi',
    'dwApi.streamApi',
    'movieMetadata.tmdbReadAccessToken',
    'movieMetadata.tmdbApiBaseUrl',
    'movieMetadata.language',
    'movieMetadata.requestTimeoutSeconds',
    'movieMetadata.maxRetries',
    'dwOauth.issuer',
    'dwOauth.audience',
    'dwOauth.clientId',
    'dwOauth.scope',
    'dwTimeout.minFastRequestMs',
    'dwTimeout.maxFastRequests',
    'dwTimeout.minSlowRequestMs',
    'scheduler.enabled',
    'scheduler.maxWorkers',
    'scheduler.stalledTaskTimeoutMinutes',
    'scheduler.defaultMaxRetries',
    'scheduler.retryBackoffSeconds',
    'newEpisodeSchedule.findEpisodesCronEnabled',
    'newEpisodeSchedule.findEpisodesCron',
    'newEpisodeSchedule.quickCheckCronEnabled',
    'newEpisodeSchedule.quickCheckCron',
    'newEpisodeSchedule.fullRescanCronEnabled',
    'newEpisodeSchedule.fullRescanCron',
    'newEpisodeSchedule.metadataRefreshIntervals',
    'newEpisodeSchedule.upcomingAndLive',
    'newEpisodeSchedule.pendingUpcomingMinutes',
    'newEpisodeSchedule.pendingStartingMinutes',
    'newEpisodeSchedule.pendingLiveMinutes',
    'siteSettings',
    'downloadProfileDefaults.upgradeCheck',
    'downloadProfileDefaults.upgradeAfterDays',
    'downloadProfileDefaults.upgradeRepeat',
    'downloadProfileDefaults.upgradeImprovements',
    'downloadProfileDefaults.upgradeLengthMinutes',
    'downloadProfileDefaults.autoSubtitles',
    'episodeStatusTiming.publishedFinalAfterMinutes',
    'episodeStatusTiming.dwProcessingMaxMinutes',
    'downloadSettings.verifyDownloadsCronEnabled',
    'downloadSettings.verifyDownloadsCron',
    'downloadSettings.maxConcurrentDownloads',
    'downloadSettings.maxDownloadAttempts',
    'downloadSettings.episodeDownloadDelayMinutes',
    'downloadSettings.dailyDownloadLimit',
    'downloadSettings.ensureSafeDelay',
    'downloadSettings.downloadTimeoutSeconds',
    'downloadSettings.downloadRoot',
    'downloadSettings.downloadMode',
    'downloadSettings.fileChanges',
    'downloadSettings.thumbnailMode',
    'downloadSettings.metadataMode',
    'downloadSettings.downloadCollectionAssets',
    'downloadSettings.collectionArtworkFallbackFormat',
    'downloadSettings.temporaryDownloadRoot',
    'downloadSettings.streamCacheRoot',
    'downloadSettings.quickDownloadRoot',
    'downloadSettings.thumbnailRoot',
    'downloadSettings.lockRoot',
    'downloadSettings.streamCacheRetentionSeconds',
    'downloadSettings.filenameRestrictionMode',
    'downloadSettings.remuxVideoToMp4',
    'downloadSettings.ffmpegPath',
    'downloadSettings.speedLimitMode',
    'downloadSettings.speedLimitMbps',
    'downloadSettings.pauseAtNight',
    'downloadSettings.pauseStart',
    'downloadSettings.pauseEnd',
    'youtubeApi.dailyQuota',
    'youtubeApi.checksQuota',
    'youtubeApi.searchQuota',
    'youtubeApi.usageLogEnabled',
    'youtubeApi.usageLogMaxLines',
    'fileWatcher.enabled',
    'fileWatcher.scanCronEnabled',
    'fileWatcher.scanCron',
    'fileWatcher.verifyFileSize',
    'collectionHealth.checkCronEnabled',
    'collectionHealth.checkCron',
    'quickDownload.defaultKind',
    'quickDownload.defaultQuality',
    'quickDownload.defaultContainer',
    'quickDownload.defaultCodec',
    'quickDownload.defaultAudioFormat',
    'quickDownload.defaultMp3Bitrate',
    'quickDownload.embedMetadata',
    'quickDownload.embedArtwork',
    'quickDownload.titlesFromDescription',
    'quickDownload.keepDownloadedMinutes',
    'quickDownload.keepUnclaimedHours',
    'quickDownload.keepFreeGigabytes',
    'quickDownload.keepHistory',
    'quickDownload.historyRetentionDays',
    'quickDownload.maxQuality',
    'quickDownload.allowMp4',
    'quickDownload.allowMkv',
    'quickDownload.allowM4a',
    'quickDownload.allowMp3',
    'quickDownload.fixedCodec',
    'quickDownload.maxFileGigabytes',
    'quickDownload.maxDurationMinutes',
    'quickDownload.allowedSites',
    'quickDownload.blockedSites',
    'quickDownload.otherSites',
    'quickDownload.lockToDefaults',
    'quickDownload.allowCollections',
    'quickDownload.maxCollectionVideos',
] as const

export const SettingsFieldPathSchema = z.enum(SETTINGS_FIELD_PATHS)
export type SettingsFieldPath = z.infer<typeof SettingsFieldPathSchema>

export const SettingsUpdateSchema = z.object({
    values: SettingsValuesSchema,
    changedFields: z.array(SettingsFieldPathSchema).min(1),
})
export type SettingsUpdate = z.infer<typeof SettingsUpdateSchema>

export const SettingsValidationIssueSchema = z.object({
    field: SettingsFieldPathSchema,
    code: z.enum(['cron_expression_invalid', 'worker_cron_interval_too_short']),
    message: z.string(),
    source: z.string(),
})
export type SettingsValidationIssue = z.infer<typeof SettingsValidationIssueSchema>

export const SettingsReadSchema = z.object({
    values: SettingsValuesSchema,
    configuredFields: z.array(SettingsFieldPathSchema),
    environmentOverrides: z.record(z.string(), z.string()),
    downloadStorage: DownloadStorageInspectionSchema,
    validationIssues: z.array(SettingsValidationIssueSchema),
    updatedAt: ApiDateTimeSchema.nullable(),
})
export type SettingsRead = z.infer<typeof SettingsReadSchema>

export const SpeedLimitStatusSchema = z.object({
    limitMbps: z.number().nullable(),
    estimateMbps: z.number().nullable(),
    pausedUntil: ApiDateTimeSchema.nullable(),
})
export type SpeedLimitStatus = z.infer<typeof SpeedLimitStatusSchema>
