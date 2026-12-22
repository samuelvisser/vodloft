import type {
    DownloadMode,
    FilenameRestrictionMode,
    MetadataMode,
    CollectionArtworkFallbackFormat,
    ThumbnailMode,
} from '../../types/schemas/settings'
import ReadMore from '../../utils/ReadMore'
import {FILE_CHANGES_SETTING, NOT_MODIFIED_REASON} from '../../lib/fileChanges'
import {createSelectRegistry} from '../../utils/selectRegistry'
import {FilenameRestrictionModeReg} from '../../types/local_media_profile'
import {AutoSubtitlesReg} from '../../types/quality'
import {UpgradeImprovementSchema} from '../../types/schemas/download_profile'
import {UpgradeRepeatReg} from '../../types/schemas/siteSettings'
import {frontendOperationDefinitions} from '../../lib/operationDefinitions'
import CronEditor from './CronEditor'
import SpeedSettings from './SpeedSettings'
import SiteSettingsCard, {ImprovementChoices} from './SiteSettingsCard'
import type {SettingsTabProps} from './SettingsTabTypes'
import {
    DurationField,
    NumberField,
    SelectField,
    SettingsDisclosure,
    SettingsSection,
    TextField,
    ToggleField,
} from './SettingsControls'

const DownloadModeReg = createSelectRegistry('DownloadMode', {
    direct: {label: 'Save directly to downloads'},
    temporary: {label: 'Save to temporary folder first'},
})

const FileChangesReg = createSelectRegistry('FileChanges', {
    download_only: {label: 'Download only'},
    allow_retention: {label: 'Allow retention'},
    modify_files: {label: 'Modify files'},
})

const CACHE_INSIDE = 'With Download only, VODLoft keeps this inside the container, in its temporary folder, where it can '
    + 'delete what it no longer needs.'

const ThumbnailModeReg = createSelectRegistry('ThumbnailMode', {
    no_thumbnail: {label: 'No thumbnail'},
    embed: {label: 'Embed in media'},
    sidecar: {label: 'Download besides media'},
    embed_and_sidecar: {label: 'Both embed and download'},
})

const MetadataModeReg = createSelectRegistry('MetadataMode', {
    no_metadata: {label: 'No metadata'},
    embed: {label: 'Embed in media'},
    nfo: {label: 'Download as NFO'},
    embed_and_nfo: {label: 'Both embed and download'},
})

const CollectionArtworkFallbackFormatReg = createSelectRegistry('CollectionArtworkFallbackFormat', {
    jpg: {label: 'JPEG'},
    png: {label: 'PNG'},
})

export function EnsureSafeDelayToggle({
    delayMinutes,
    checked,
    onChange,
    environmentVariable,
}: {
    delayMinutes: number
    checked: boolean
    onChange: (checked: boolean) => void
    environmentVariable?: string
}) {
    if (delayMinutes <= 0) return null

    return (
        <ToggleField
            id="settings-ensure-safe-delay"
            label="Ensure Safe Delay"
            checked={checked}
            environmentVariable={environmentVariable}
            onChange={onChange}
            help={
                <ReadMore summary={<span>Use a deliberately conservative timestamp when applying the episode download delay.</span>}>
                    <p>
                        Unfortunately, a source does not always provide an accurate time at which an episode was published.
                        The time they define as published differs wildly per collection, and is at times very inaccurate. Therefore, to
                        apply the download delay, VODLoft tries to make a best- effort guess when the episode was published based
                        primarily on when it observed it being published, but with with fallback to other timestamps or the official
                        time as reported by the source if VODLoft cannot prove it was online while the episode was published.
                    </p>
                    <p>
                        When this setting is enabled, that best- effort guess is replaced by the timestamp VODLoft first recorded
                        the episode being published. In this way, you can be sure downloads never automatically happen before at
                        least it's configured delay after publishing.
                    </p>
                    <p>
                        The disadvantage of that approach is that, if VODLoft was shut down when the episode was published, the
                        date at which it recorded it being published might vary wildly from the actual date, especially if VODLoft
                        was down for an extended time. Therefore this conservative value is not used by default.
                    </p>
                </ReadMore>
            }
        />
    )
}

function childPath(root: string, name: string) {
    const trimmedRoot = root.trim()
    if (!trimmedRoot) return ''
    const separator = trimmedRoot.includes('\\') && !trimmedRoot.includes('/') ? '\\' : '/'
    return `${trimmedRoot.replace(/[\\/]+$/, '')}${separator}${name}`
}

export default function DownloadsSettingsTab({
                                                 draft,
                                                 updateDraft,
                                                 environmentVariableFor,
                                                 errorFor,
                                                 isFieldExplicit,
                                                 isFieldDirty,
                                                 downloadStorage,
                                             }: SettingsTabProps) {
    const temporaryDownloadRoot = draft.downloadSettings.temporaryDownloadRoot
    // Download only replaces no file and keeps its caches inside the container.
    const downloadOnly = draft.downloadSettings.fileChanges === 'download_only'
    const streamCacheRoot = (
        !isFieldExplicit('downloadSettings.streamCacheRoot')
        && !isFieldDirty('downloadSettings.streamCacheRoot')
    )
        ? childPath(draft.downloadSettings.downloadRoot, '.vodloft-stream-cache')
        : draft.downloadSettings.streamCacheRoot
    const quickDownloadRoot = (
        !isFieldExplicit('downloadSettings.quickDownloadRoot')
        && !isFieldDirty('downloadSettings.quickDownloadRoot')
    )
        ? childPath(draft.downloadSettings.downloadRoot, '.vodloft-quick-downloads')
        : draft.downloadSettings.quickDownloadRoot

    const storageInspectionIsCurrent = ![
        'downloadSettings.downloadRoot',
        'downloadSettings.temporaryDownloadRoot',
        'downloadSettings.downloadMode',
    ].some((path) => isFieldDirty(path as Parameters<typeof isFieldDirty>[0]))
    const downloadRootIsRemote = downloadStorage?.downloadRoot.storageKind === 'remote'
    const temporaryRootIsRemote = downloadStorage?.temporaryDownloadRoot.storageKind === 'remote'
    const temporarySharesRemoteFilesystem = (
        draft.downloadSettings.downloadMode === 'temporary'
        && downloadRootIsRemote
        && temporaryRootIsRemote
        && downloadStorage?.sameFilesystem === true
    )

    let storageAdvisory: string | null = null
    if (storageInspectionIsCurrent) {
        if (temporarySharesRemoteFilesystem) {
            storageAdvisory = 'The temporary folder and download library are on the same network filesystem. Temporary mode therefore does not keep remuxing and metadata processing local. Use a local temporary folder to reduce repeated network I/O.'
        } else if (draft.downloadSettings.downloadMode === 'temporary' && temporaryRootIsRemote) {
            storageAdvisory = 'The temporary download folder appears to be on network storage. Remuxing and metadata embedding repeatedly read and rewrite the media in this folder, so local temporary storage can substantially improve processing performance.'
        } else if (draft.downloadSettings.downloadMode === 'direct' && downloadRootIsRemote) {
            storageAdvisory = 'The download storage appears to be a network filesystem. Direct mode performs remuxing and metadata embedding against that storage; temporary mode with a local temporary folder can substantially reduce network I/O.'
        }
    }

    return (
        <>
            <SettingsSection
                title="Storage and filenames"
                description="Where downloads are written and how filenames are made compatible with other systems."
            >
                <TextField
                    id="settings-download-root"
                    label="Download root"
                    value={draft.downloadSettings.downloadRoot}
                    error={errorFor('downloadSettings.downloadRoot')}
                    environmentVariable={environmentVariableFor('downloadSettings.downloadRoot')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.downloadRoot = value
                    })}
                    help="Local Media Profile output paths are resolved from this storage location where applicable."
                    wide
                />
                <TextField
                    id="settings-temporary-download-root"
                    label="Temporary download folder"
                    value={temporaryDownloadRoot}
                    error={errorFor('downloadSettings.temporaryDownloadRoot')}
                    environmentVariable={environmentVariableFor('downloadSettings.temporaryDownloadRoot')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.temporaryDownloadRoot = value
                    })}
                    help="Used whenever the system default or a Local Media Profile is set to save to a temporary folder first. By default VODLoft uses local temporary storage so remuxing and metadata processing do not repeatedly read and rewrite a network media library."
                    wide
                />
                {storageAdvisory ? (
                    <div className="settings-storage-advisory settings-field--wide" role="status">
                        <strong>Storage performance</strong>
                        <span>{storageAdvisory}</span>
                    </div>
                ) : null}
                <TextField
                    id="settings-stream-cache-root"
                    label="Stream Video Cache folder"
                    value={streamCacheRoot}
                    disabled={downloadOnly}
                    error={errorFor('downloadSettings.streamCacheRoot')}
                    environmentVariable={environmentVariableFor('downloadSettings.streamCacheRoot')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.streamCacheRoot = value
                    })}
                    help={downloadOnly ? CACHE_INSIDE : (
                        <ReadMore summary="Stores the video VODLoft prepares while it streams episodes to your apps.">
                            <p>
                                By default, the cache lives in <code>.vodloft-stream-cache</code> inside the download root.
                            </p>
                            <p>
                                You may explicitly place it anywhere VODLoft can write, including container-local storage such
                                as <code>/tmp/vodloft-stream-cache</code>. A container-local cache does not need a host volume, but is lost when the
                                container is recreated.
                            </p>
                        </ReadMore>
                    )}

                />
                <TextField
                    id="settings-quick-download-root"
                    label="Quick download folder"
                    value={quickDownloadRoot}
                    disabled={downloadOnly}
                    error={errorFor('downloadSettings.quickDownloadRoot')}
                    environmentVariable={environmentVariableFor('downloadSettings.quickDownloadRoot')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.quickDownloadRoot = value
                    })}
                    help={downloadOnly ? CACHE_INSIDE : "Where quick downloads are prepared and kept until they are fetched. By default it is .vodloft-quick-downloads inside the download root, so ready files survive a container update. Container-local storage loses them when the container is recreated."}
                    wide
                />
                <TextField
                    id="settings-thumbnail-root"
                    label="Thumbnail folder"
                    value={draft.downloadSettings.thumbnailRoot}
                    error={errorFor('downloadSettings.thumbnailRoot')}
                    environmentVariable={environmentVariableFor('downloadSettings.thumbnailRoot')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.thumbnailRoot = value
                    })}
                    help="Where VODLoft keeps the thumbnails it makes itself, such as the first frame of a video that has no thumbnail. By default it is the thumbnails folder next to the config file, so they stay out of your library and survive a container update."
                    wide
                />
                <TextField
                    id="settings-lock-root"
                    label="Lock folder"
                    value={draft.downloadSettings.lockRoot}
                    error={errorFor('downloadSettings.lockRoot')}
                    environmentVariable={environmentVariableFor('downloadSettings.lockRoot')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.lockRoot = value
                    })}
                    help="Where VODLoft keeps the small lock files that stop two tasks from changing the same artwork or episode numbering at once. By default it is the locks folder next to the config file, so they stay out of your library."
                    wide
                />
                <DurationField
                    id="settings-stream-cache-retention"
                    label="Stream Video Cache retention period"
                    value={draft.downloadSettings.streamCacheRetentionSeconds}
                    backendUnit="seconds"
                    error={errorFor('downloadSettings.streamCacheRetentionSeconds')}
                    environmentVariable={environmentVariableFor('downloadSettings.streamCacheRetentionSeconds')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.streamCacheRetentionSeconds = value
                    })}
                    help="Cached video expires after this much time without being served. Serving a cached MP4 refreshes its retention period."
                />
                <SelectField
                    id="settings-file-changes"
                    label={FILE_CHANGES_SETTING}
                    value={draft.downloadSettings.fileChanges}
                    registry={FileChangesReg}
                    error={errorFor('downloadSettings.fileChanges')}
                    environmentVariable={environmentVariableFor('downloadSettings.fileChanges')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.fileChanges = value as typeof next.downloadSettings.fileChanges
                        // A download made in its folder is changed there while it is made.
                        if (value !== 'modify_files') next.downloadSettings.downloadMode = 'temporary'
                    })}
                    help={
                        <ReadMore summary="What VODLoft may do to a file once it is downloaded.">
                            <p>
                                <strong>Download only</strong> is for a download folder where VODLoft may add files and
                                nothing else, such as a share that only lets it write new files. VODLoft never deletes,
                                replaces, renames or changes a downloaded file, and hides the settings that would. Its
                                caches stay inside the container, where it can clean them up.
                            </p>
                            <p>
                                <strong>Allow retention</strong> lets VODLoft delete files, such as older episodes a
                                Download Profile no longer keeps, and replace a file with a better version. It renames
                                a file only within its folder, and never moves or changes one.
                            </p>
                            <p>
                                <strong>Modify files</strong> lets VODLoft do everything: move files to a new folder and
                                write new metadata into them.
                            </p>
                            <p>
                                Unless VODLoft may modify files, it always downloads to the temporary folder first, and a
                                new folder or new metadata only applies to new downloads.
                            </p>
                        </ReadMore>
                    }
                />
                <SelectField
                    id="settings-download-mode"
                    label="Default download behavior"
                    value={draft.downloadSettings.downloadMode}
                    registry={DownloadModeReg}
                    disabledOptions={draft.downloadSettings.fileChanges === 'modify_files' ? undefined : {direct: NOT_MODIFIED_REASON}}
                    error={errorFor('downloadSettings.downloadMode')}
                    environmentVariable={environmentVariableFor('downloadSettings.downloadMode')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.downloadMode = value as DownloadMode
                    })}
                    help={
                        <ReadMore summary="Choose whether incomplete downloads are written in their destination or staged elsewhere first.">
                            <p>
                                <strong>Save directly to downloads</strong> writes temporary files next to the final media file and reserves the final
                                filename while downloading.
                            </p>
                            <p>
                                <strong>Save to temporary folder first</strong> keeps all download and remux work in the temporary folder. Only after
                                the media is complete does VODLoft choose an unused final filename and publish it to the destination.
                            </p>
                            <p>
                                The temporary folder may be on a different filesystem from the media library, including local storage while the
                                library itself is on SMB, NFS, or another network mount. If a cross-filesystem copy is required, VODLoft copies the
                                already-complete media to a hidden <code>.part</code> publication file on the destination filesystem and only then
                                renames it to the final media filename.
                            </p>
                            <p>
                                Temporary mode is particularly useful when the destination folder is used by a media server and you do not want it to
                                pick up partly downloaded or empty media files.
                            </p>
                            <p>Local Media Profiles default to System and can override this setting individually.</p>
                        </ReadMore>
                    }
                />
                <SelectField
                    id="settings-thumbnail-mode"
                    label="Default thumbnail behavior"
                    value={draft.downloadSettings.thumbnailMode}
                    registry={ThumbnailModeReg}
                    error={errorFor('downloadSettings.thumbnailMode')}
                    environmentVariable={environmentVariableFor('downloadSettings.thumbnailMode')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.thumbnailMode = value as ThumbnailMode
                    })}
                    help={
                        <ReadMore summary="Choose how VODLoft stores the source's thumbnail for downloaded media.">
                            <p><strong>No thumbnail</strong> keeps downloads media-only.</p>
                            <p><strong>Embed in media</strong> stores the thumbnail as cover artwork inside the downloaded media file.</p>
                            <p><strong>Download besides media</strong> writes the image alongside the final media file, using the same basename.</p>
                            <p><strong>Both embed and download</strong> does both.</p>
                            <p>HLS bundles cannot contain embedded file metadata, so only the NFO part applies when selected.</p>
                            <p>Local Media Profiles default to System and can override this setting individually.</p>
                        </ReadMore>
                    }
                />
                <SelectField
                    id="settings-metadata-mode"
                    label="Default metadata behavior"
                    value={draft.downloadSettings.metadataMode}
                    registry={MetadataModeReg}
                    error={errorFor('downloadSettings.metadataMode')}
                    environmentVariable={environmentVariableFor('downloadSettings.metadataMode')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.metadataMode = value as MetadataMode
                    })}
                    help={
                        <ReadMore summary="Choose how VODLoft stores metadata for downloaded media.">
                            <p><strong>No metadata</strong> leaves the downloaded media without VODLoft-generated metadata.</p>
                            <p><strong>Embed in media</strong> writes metadata such as titles, dates and available episode or movie details into
                                supported media containers.</p>
                            <p><strong>Download as NFO</strong> writes a same-basename NFO file beside the downloaded media.</p>
                            <p><strong>Both embed and download</strong> does both.</p>
                            <p>Local Media Profiles default to System and can override this setting individually.</p>
                        </ReadMore>
                    }
                />
                <ToggleField
                    id="settings-collection-assets"
                    label="Download collection assets"
                    checked={draft.downloadSettings.downloadCollectionAssets}
                    environmentVariable={environmentVariableFor('downloadSettings.downloadCollectionAssets')}
                    onChange={(checked) => updateDraft((next) => {
                        next.downloadSettings.downloadCollectionAssets = checked
                    })}
                    help="Save poster, fanart, square artwork and clearlogo.png in each collection's inferred shared folder. Native JPEG and PNG formats are preserved. Local Media Profiles can inherit or override this setting. Existing custom artwork is preserved."
                    wide
                />
                <SelectField
                    id="settings-collection-artwork-fallback-format"
                    label="Collection artwork fallback format"
                    value={draft.downloadSettings.collectionArtworkFallbackFormat}
                    registry={CollectionArtworkFallbackFormatReg}
                    error={errorFor('downloadSettings.collectionArtworkFallbackFormat')}
                    environmentVariable={environmentVariableFor('downloadSettings.collectionArtworkFallbackFormat')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.collectionArtworkFallbackFormat = value as CollectionArtworkFallbackFormat
                    })}
                    help="Used only when upstream collection artwork is neither JPEG nor PNG. Clear logos are always stored as PNG to preserve transparency."
                />
                <SelectField
                    id="settings-filename-restriction-mode"
                    label="Default filename restrictions"
                    value={draft.downloadSettings.filenameRestrictionMode}
                    registry={FilenameRestrictionModeReg}
                    error={errorFor('downloadSettings.filenameRestrictionMode')}
                    environmentVariable={environmentVariableFor('downloadSettings.filenameRestrictionMode')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.filenameRestrictionMode = value as FilenameRestrictionMode
                    })}
                    help={
                        <ReadMore summary={<span>The filename mode of Local Media Profiles set to System, and the one quick downloads use.</span>}>
                            <p>
                                A Local Media Profile can also have a filename mode of its own, so a Windows-compatible
                                library can sit beside an ASCII-only copy for a car stereo. Files you already have keep
                                their names until you rename a profile's files.
                            </p>
                            <p>
                                <strong>Minimal restrictions</strong> preserves Unicode and punctuation,
                                <strong> Windows-compatible</strong> replaces what Windows does not allow, and
                                <strong> Restricted</strong> uses ASCII-only names without spaces or ampersands.
                            </p>
                        </ReadMore>
                    }
                />
            </SettingsSection>

            <SettingsSection
                title="Download processing"
                description="Limits and retry behaviour for downloads started by VODLoft."
            >
                <DurationField
                    id="settings-episode-download-delay"
                    label="Episode download delay"
                    value={draft.downloadSettings.episodeDownloadDelayMinutes}
                    backendUnit="minutes"
                    error={errorFor('downloadSettings.episodeDownloadDelayMinutes')}
                    environmentVariable={environmentVariableFor('downloadSettings.episodeDownloadDelayMinutes')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.episodeDownloadDelayMinutes = value
                    })}
                    help={
                        <ReadMore summary={<span>Delay before downloading published episodes.</span>}>
                            <p>
                                Sometimes when an episode has just been published, its length is mere minutes even for hours long
                                episodes. Presumably, the source is still processing it on their end even while their API reports
                                it as fully ready.
                            </p>
                            <p>
                                This delay applies to automatic downloads. For manual downloads, you can choose to wait until the delay expires or download immediately.
                                Set the delay to 0 to disable it. Each Site can have a delay of its own, or none, under Sites below.
                            </p>
                        </ReadMore>
                    }
                />
                <EnsureSafeDelayToggle
                    delayMinutes={draft.downloadSettings.episodeDownloadDelayMinutes}
                    checked={draft.downloadSettings.ensureSafeDelay}
                    environmentVariable={environmentVariableFor('downloadSettings.ensureSafeDelay')}
                    onChange={(checked) => updateDraft((next) => {
                        next.downloadSettings.ensureSafeDelay = checked
                    })}
                />
                <NumberField
                    id="settings-download-concurrency"
                    label="Concurrent downloads"
                    value={draft.downloadSettings.maxConcurrentDownloads}
                    min={1}
                    error={errorFor('downloadSettings.maxConcurrentDownloads')}
                    environmentVariable={environmentVariableFor('downloadSettings.maxConcurrentDownloads')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.maxConcurrentDownloads = value
                    })}
                    help="Higher values finish queues faster but use more CPU, bandwidth and disk I/O."
                />
                <NumberField
                    id="settings-download-attempts"
                    label="Maximum attempts"
                    value={draft.downloadSettings.maxDownloadAttempts}
                    min={1}
                    error={errorFor('downloadSettings.maxDownloadAttempts')}
                    environmentVariable={environmentVariableFor('downloadSettings.maxDownloadAttempts')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.maxDownloadAttempts = value
                    })}
                    help="Maximum automatic attempts before a download is marked as failed."
                />
                <NumberField
                    id="settings-daily-download-limit"
                    label="Automatic downloads per day"
                    value={draft.downloadSettings.dailyDownloadLimit}
                    min={0}
                    max={10000}
                    unit="per Site"
                    error={errorFor('downloadSettings.dailyDownloadLimit')}
                    environmentVariable={environmentVariableFor('downloadSettings.dailyDownloadLimit')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.dailyDownloadLimit = value
                    })}
                    help={
                        <ReadMore summary={<span>How many downloads VODLoft starts on its own on one Site in 24 hours. 0 means no limit.</span>}>
                            <p>
                                Sites such as YouTube may slow down or block an account or address that downloads a lot at once.
                                Once a Site reaches its number, its next automatic downloads wait until the oldest is a day old.
                                Downloads you start yourself always start, and don't count. Each Site can have a number of its own under Sites below.
                            </p>
                        </ReadMore>
                    }
                />
                <DurationField
                    id="settings-download-timeout"
                    label="Download timeout"
                    value={draft.downloadSettings.downloadTimeoutSeconds}
                    backendUnit="seconds"
                    error={errorFor('downloadSettings.downloadTimeoutSeconds')}
                    environmentVariable={environmentVariableFor('downloadSettings.downloadTimeoutSeconds')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.downloadTimeoutSeconds = value
                    })}
                    help="Stops a single download attempt that makes no useful progress for too long."
                />
            </SettingsSection>

            <SettingsSection
                title="Per-site defaults"
                description="What a new Download Profile or Local Media Profile starts with. Changing these leaves existing profiles as they are."
            >
                <div className="settings-field settings-field--wide site-settings-system">
                    <label>System defaults</label>
                    <div className="settings-field__help">Used by every Site that follows the default, and by Sites VODLoft has not seen yet.</div>
                </div>
                {downloadOnly ? null : (<>
                <ToggleField
                    id="settings-default-upgrade-check"
                    label="Upgrade check"
                    checked={draft.downloadProfileDefaults.upgradeCheck}
                    environmentVariable={environmentVariableFor('downloadProfileDefaults.upgradeCheck')}
                    onChange={(checked) => updateDraft((next) => {
                        next.downloadProfileDefaults.upgradeCheck = checked
                    })}
                    help="Download an episode again later, and keep the new file only when it is better."
                />
                <NumberField
                    id="settings-default-upgrade-after-days"
                    label="Check after"
                    unit="days"
                    min={1}
                    max={365}
                    value={draft.downloadProfileDefaults.upgradeAfterDays}
                    error={errorFor('downloadProfileDefaults.upgradeAfterDays')}
                    environmentVariable={environmentVariableFor('downloadProfileDefaults.upgradeAfterDays')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadProfileDefaults.upgradeAfterDays = value
                    })}
                />
                <SelectField
                    id="settings-default-upgrade-repeat"
                    label="How often"
                    registry={UpgradeRepeatReg}
                    value={draft.downloadProfileDefaults.upgradeRepeat}
                    environmentVariable={environmentVariableFor('downloadProfileDefaults.upgradeRepeat')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadProfileDefaults.upgradeRepeat = value as typeof next.downloadProfileDefaults.upgradeRepeat
                    })}
                />
                <div className={`settings-field${environmentVariableFor('downloadProfileDefaults.upgradeImprovements') ? ' is-environment-managed' : ''}`}>
                    <label>Better means</label>
                    <ImprovementChoices
                        idPrefix="settings-default-improvement"
                        offered={UpgradeImprovementSchema.options}
                        value={draft.downloadProfileDefaults.upgradeImprovements}
                        onChange={(value) => updateDraft((next) => {
                            next.downloadProfileDefaults.upgradeImprovements = value
                        })}
                    />
                    <div className="settings-field__help">A Site only checks for what it can find, so it leaves the rest out.</div>
                </div>
                <NumberField
                    id="settings-default-upgrade-length"
                    label="Different length by more than"
                    unit="minutes"
                    min={1}
                    max={600}
                    value={draft.downloadProfileDefaults.upgradeLengthMinutes}
                    error={errorFor('downloadProfileDefaults.upgradeLengthMinutes')}
                    environmentVariable={environmentVariableFor('downloadProfileDefaults.upgradeLengthMinutes')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadProfileDefaults.upgradeLengthMinutes = value
                    })}
                />
                </>)}
                <SelectField
                    id="settings-default-auto-subtitles"
                    label="Auto-generated subtitles"
                    registry={AutoSubtitlesReg}
                    value={draft.downloadProfileDefaults.autoSubtitles}
                    environmentVariable={environmentVariableFor('downloadProfileDefaults.autoSubtitles')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadProfileDefaults.autoSubtitles = value as typeof next.downloadProfileDefaults.autoSubtitles
                    })}
                />
                <SiteSettingsCard
                    groups={['downloadProfile', 'localMediaProfile']} draft={draft} updateDraft={updateDraft} errorFor={errorFor}
                    help="Default follows the system defaults above. A Site with a preset starts with its own value, which you can change or set back to Default. Settings without a Default, such as SponsorBlock, only exist on the Sites that show them."
                />
            </SettingsSection>

            <SpeedSettings
                draft={draft}
                updateDraft={updateDraft}
                errorFor={errorFor}
                environmentVariableFor={environmentVariableFor}
                isFieldExplicit={isFieldExplicit}
                isFieldDirty={isFieldDirty}
            />

            <SettingsSection
                title="Video output"
                description="Controls the optional FFmpeg remux step for downloaded video."
            >
                <ToggleField
                    id="settings-remux-mp4"
                    label="Remux downloaded video to MP4"
                    checked={draft.downloadSettings.remuxVideoToMp4}
                    environmentVariable={environmentVariableFor('downloadSettings.remuxVideoToMp4')}
                    onChange={(checked) => updateDraft((next) => {
                        next.downloadSettings.remuxVideoToMp4 = checked
                    })}
                    help="Repackages compatible video streams without re-encoding them."
                    wide
                />
                <TextField
                    id="settings-ffmpeg-path"
                    label="FFmpeg executable"
                    value={draft.downloadSettings.ffmpegPath}
                    error={errorFor('downloadSettings.ffmpegPath')}
                    environmentVariable={environmentVariableFor('downloadSettings.ffmpegPath')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.ffmpegPath = value
                    })}
                    help="Use ffmpeg when it is on PATH, or enter an absolute executable path."
                    wide
                />
            </SettingsSection>

            <SettingsDisclosure
                title="Verification and file watcher"
                description="Periodic integrity checks and detection of files changed outside VODLoft."
            >
                <CronEditor
                    id="settings-verify-downloads-cron"
                    label="Verify downloads schedule"
                    runNow={{
                        definition: frontendOperationDefinitions['system.cron.verify_downloads'],
                        job: 'verify-downloads',
                        ledger: {definitionKey: 'download_profile_worker', resourceType: 'download_profile', resourceId: 0},
                    }}
                    value={draft.downloadSettings.verifyDownloadsCron}
                    enabled={draft.downloadSettings.verifyDownloadsCronEnabled}
                    error={errorFor('downloadSettings.verifyDownloadsCron')}
                    environmentVariable={environmentVariableFor('downloadSettings.verifyDownloadsCron')}
                    enabledEnvironmentVariable={environmentVariableFor('downloadSettings.verifyDownloadsCronEnabled')}
                    onChange={(value) => updateDraft((next) => {
                        next.downloadSettings.verifyDownloadsCron = value
                    })}
                    onEnabledChange={(enabled) => updateDraft((next) => {
                        next.downloadSettings.verifyDownloadsCronEnabled = enabled
                    })}
                />
                <ToggleField
                    id="settings-file-watcher-enabled"
                    label="Enable file watcher"
                    checked={draft.fileWatcher.enabled}
                    environmentVariable={environmentVariableFor('fileWatcher.enabled')}
                    onChange={(checked) => updateDraft((next) => {
                        next.fileWatcher.enabled = checked
                    })}
                    help="Scans tracked downloads for files missing, renamed or otherwise changed outside VODLoft."
                />
                <CronEditor
                    id="settings-file-watcher-cron"
                    label="File watcher schedule"
                    runNow={{
                        definition: frontendOperationDefinitions['system.cron.file_watcher'],
                        job: 'file-watcher',
                        ledger: {definitionKey: 'file_watcher', resourceType: 'collection', resourceId: 0},
                    }}
                    value={draft.fileWatcher.scanCron}
                    enabled={draft.fileWatcher.scanCronEnabled}
                    error={errorFor('fileWatcher.scanCron')}
                    environmentVariable={environmentVariableFor('fileWatcher.scanCron')}
                    enabledEnvironmentVariable={environmentVariableFor('fileWatcher.scanCronEnabled')}
                    onChange={(value) => updateDraft((next) => {
                        next.fileWatcher.scanCron = value
                    })}
                    onEnabledChange={(enabled) => updateDraft((next) => {
                        next.fileWatcher.scanCronEnabled = enabled
                    })}
                />
                <ToggleField
                    id="settings-file-size-verification"
                    label="Verify file size"
                    checked={draft.fileWatcher.verifyFileSize}
                    environmentVariable={environmentVariableFor('fileWatcher.verifyFileSize')}
                    onChange={(checked) => updateDraft((next) => {
                        next.fileWatcher.verifyFileSize = checked
                    })}
                    help={
                        <ReadMore summary="Detects truncated or externally replaced files in addition to missing files.">
                            <p>
                                If this setting is enabled, VODLoft will consider a file whose size is either zero
                                or smaller than it was when it was first downloaded a corrupt file and treats it as such.
                            </p>
                        </ReadMore>
                    }
                />
            </SettingsDisclosure>
        </>
    )
}