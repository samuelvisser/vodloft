import {ReactNode} from 'react'
import {get, UseFormReturn} from 'react-hook-form'
import Switch from 'react-switch'
import Select from '../common/Select'
import SegmentedOptions from '../SegmentedOptions/SegmentedOptions'
import ReadMore from '../../utils/ReadMore'
import {createSelectRegistry} from '../../utils/selectRegistry'
import {PreferredFormatReg} from '../../types/local_media_profile'
import {RssHlsOutputModes, RssVideoOutputModeReg} from '../../types/stream_profile'
import {episodeTagLabel} from '../../types/schemas/source'
import {
    STREAM_SITE_SETTINGS,
    type StreamProfileSiteOptions,
    type StreamSiteOptions,
    type StreamSiteSetting,
    type StreamSiteSettings,
} from '../../types/schemas/stream_profile_site'

export type SiteFieldsMode = 'rss' | 'iptv' | 'webdav'

export const VIDEO_FORMATS = new Set(['format_4k', 'format_1080p', 'format_720p', 'format_360p'])

const StreamPreferredFormatReg = createSelectRegistry('StreamPreferredFormat', {
    format_4k: {label: PreferredFormatReg.getLabel('format_4k')},
    format_1080p: {label: PreferredFormatReg.getLabel('format_1080p')},
    format_720p: {label: PreferredFormatReg.getLabel('format_720p')},
    format_360p: {label: PreferredFormatReg.getLabel('format_360p')},
    format_audio_only: {label: PreferredFormatReg.getLabel('format_audio_only')},
})

// The MP4 output that takes the place of an HLS one on a Site that has no HLS video.
const MP4_FOR_HLS: Record<string, string> = {audio_hls: 'audio_mp4', mp4_hls: 'mp4'}

const APPS: Record<SiteFieldsMode, string> = {rss: 'podcast app', iptv: 'TV app', webdav: 'media player'}

/** Site names in a sentence: "YouTube", "YouTube and Vimeo", "YouTube, Vimeo and TikTok". */
export function siteNamesIn(names: readonly string[]): string {
    return names.length < 2 ? (names[0] ?? '') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** What one field edits: the rows of every Site for a field shown once, or one Site's row in its section. */
export type SiteFieldScope = {
    form: UseFormReturn<any>
    mode: SiteFieldsMode
    options: StreamProfileSiteOptions
    /** Indexes in the form's `sites`, which follow the order of `options.sites`. */
    rows: number[]
    onEpisodeTypesChanged: () => void
}

function rowsOf(scope: SiteFieldScope): StreamSiteSettings[] {
    const sites = (scope.form.watch('sites') ?? []) as StreamSiteSettings[]
    return scope.rows.map((index) => sites[index]).filter(Boolean)
}

function siteOf(scope: SiteFieldScope): StreamSiteOptions {
    return scope.options.sites[scope.rows[0]]
}

function setRows(scope: SiteFieldScope, name: keyof StreamSiteSettings, value: unknown) {
    for (const index of scope.rows) {
        scope.form.setValue(`sites.${index}.${name}`, value, {shouldDirty: true, shouldValidate: true})
    }
}

function errorOf(scope: SiteFieldScope, name: string): string | undefined {
    const {errors} = scope.form.formState
    const error = scope.rows.map((index) => get(errors, `sites.${index}.${name}`)).find(Boolean) as {message?: unknown} | undefined
    return error?.message ? String(error.message) : undefined
}

const fieldId = (scope: SiteFieldScope, name: string) => `stream-site-${scope.rows.join('-')}-${name}`

function isVideo(row: StreamSiteSettings) {
    return VIDEO_FORMATS.has(row.preferredFormat)
}

/** Whether a row can stream live episodes: its Site streams them, and the row serves video in a way that plays them. */
export function offersLive(mode: SiteFieldsMode, site: StreamSiteOptions, row: StreamSiteSettings) {
    if (!site.choices.streamLiveEpisodes.includes(true) || !isVideo(row)) return false
    return mode !== 'rss' || RssHlsOutputModes.has(row.videoOutputMode ?? '')
}

/** Whether a setting shows for these rows: their Site has a choice, and the rows' other values make it matter. */
export function showsSetting(scope: SiteFieldScope, setting: StreamSiteSetting): boolean {
    const rows = rowsOf(scope)
    if (!rows.length) return false
    const site = siteOf(scope)
    switch (setting) {
        case 'sources':
            return scope.mode !== 'webdav' && site.choices.sources.length > 1
        case 'preferredFormat':
            return site.choices.preferredFormat.length > 1
        case 'epIdTypeList':
            return site.choices.epIdTypeList.length > 1
        case 'preferExactMatch':
            return site.choices.preferExactMatch.length > 1
                && rows.some((row) => row.useDownloads && row.useSourceStream && isVideo(row))
        case 'videoOutputMode':
            return scope.mode === 'rss' && site.choices.videoOutputMode.length > 1 && rows.some(isVideo)
        case 'proxySourceStream':
            return site.choices.proxySourceStream.length > 1 && rows.some((row) => row.useSourceStream && isVideo(row))
        case 'streamLiveEpisodes':
            return scope.mode !== 'webdav'
                && scope.rows.some((index, at) => rows[at] && offersLive(scope.mode, scope.options.sites[index], rows[at]))
    }
}

function FieldRow({id, label, error, help, children}: {id: string; label: ReactNode; error?: string; help?: ReactNode; children: ReactNode}) {
    return (
        <div className="form-row">
            <label htmlFor={id}>{label}</label>
            {children}
            {error && (
                <div id={`${id}-error`} className="error" role="alert" aria-live="polite">{error}</div>
            )}
            {help ? <div className="help" id={`${id}-help`}>{help}</div> : null}
        </div>
    )
}

function SwitchField({scope, name, label, help}: {scope: SiteFieldScope; name: keyof StreamSiteSettings; label: string; help: ReactNode}) {
    const id = fieldId(scope, name)
    const error = errorOf(scope, name)
    const [row] = rowsOf(scope)
    return (
        <FieldRow id={id} label={label} error={error} help={help}>
            <Switch
                id={id}
                checked={!!row?.[name]}
                onChange={(checked) => setRows(scope, name, checked)}
                onColor="#0ea5e9"
                offColor="#d1d5db"
                uncheckedIcon={false}
                checkedIcon={false}
                aria-invalid={!!error}
                aria-describedby={error ? `${id}-error` : `${id}-help`}
            />
        </FieldRow>
    )
}

function SourcesField({scope}: {scope: SiteFieldScope}) {
    const [row] = rowsOf(scope)
    const site = siteOf(scope)
    const name = siteNamesIn(scope.rows.map((index) => scope.options.sites[index].siteName))
    const topHeight = site.streamVideoHeights.length ? Math.max(...site.streamVideoHeights) : null
    const fileHeight = site.streamFileHeight
    const id = fieldId(scope, 'sources')
    const error = errorOf(scope, 'useDownloads') ?? errorOf(scope, 'useSourceStream')
    return (
        <div className="form-row">
            <label id={id}>Streaming sources</label>
            <SegmentedOptions
                name={id}
                multiple
                ariaLabelledBy={id}
                options={[
                    {
                        value: 'downloads',
                        label: 'Use Downloads',
                        description: (
                            <ReadMore summary={<span>Stream downloaded media when available.</span>}>
                                <p>If enabled, downloaded media within VODLoft can be used when streaming.</p>
                                <p>Streaming downloaded media usually improves the stability of the stream
                                    and ensures a consistent experience.</p>
                            </ReadMore>
                        ),
                    },
                    {
                        value: 'stream',
                        label: `Use ${name} stream`,
                        description: (
                            <ReadMore summary={<span>Stream episodes straight from {name}.</span>}>
                                <p>
                                    If enabled, VODLoft can stream episodes straight from {name}, without downloading
                                    them first.
                                </p>
                                <p>
                                    If Use Downloads is enabled too, VODLoft will prefer downloaded media, but stream
                                    directly when no downloaded media exists.
                                </p>
                                <p>
                                    This could come in handy if you only intend to download a few of the latest episodes,
                                    but still want to retain the ability to stream many more.
                                </p>
                                {topHeight && fileHeight && topHeight > fileHeight ? (
                                    <p>
                                        {site.siteName} streams video at up to {topHeight}p. As an MP4, it plays at {fileHeight}p
                                        until VODLoft has prepared the higher quality, which it starts for the newest episodes as soon as your
                                        podcast app fetches the feed.
                                    </p>
                                ) : null}
                            </ReadMore>
                        ),
                    },
                ]}
                value={[
                    ...(row?.useDownloads ? ['downloads'] : []),
                    ...(row?.useSourceStream ? ['stream'] : []),
                ]}
                onChange={(values) => {
                    const chosen = Array.isArray(values) ? values : [values]
                    setRows(scope, 'useDownloads', chosen.includes('downloads'))
                    setRows(scope, 'useSourceStream', chosen.includes('stream'))
                }}
            />
            {error && <div className="error" role="alert" aria-live="polite">{error}</div>}
        </div>
    )
}

function PreferredFormatField({scope}: {scope: SiteFieldScope}) {
    const rows = rowsOf(scope)
    const site = siteOf(scope)
    const name = siteNamesIn(scope.rows.map((index) => scope.options.sites[index].siteName))
    const id = fieldId(scope, 'preferredFormat')
    const error = errorOf(scope, 'preferredFormat')
    const value = rows[0]?.preferredFormat
    const offered = site.choices.preferredFormat
    const fromDownloads = scope.mode === 'webdav' || rows.some((row) => row.useDownloads)
    if (fromDownloads) {
        const options = StreamPreferredFormatReg.options.filter((option) => offered.includes(option.value))
        return (
            <FieldRow
                id={id}
                label="Preferred format"
                error={error}
                help={scope.mode === 'webdav' ? (
                    <ReadMore summary={<span>The format of the downloads the share lists.</span>}>
                        <p>A video share lists the downloaded MP4 video nearest to this format, whether a Download Profile or a manual download made it. Set it to &apos;Audio Only&apos; for a share of audio files.</p>
                        <p>HLS downloads are kept as many small parts instead of one file, so a share cannot list them.</p>
                    </ReadMore>
                ) : (
                    <ReadMore summary={<span>Content type to prefer while streaming.</span>}>
                        <p>Serves the specified content type if available. If not, it will try to serve the next best option by default.</p>
                        <p>If you need audio-only content, you can set this to &apos;Audio Only&apos; to stream audio only.</p>
                    </ReadMore>
                )}
            >
                <Select
                    inputId={id}
                    options={options}
                    value={options.find((option) => option.value === value) ?? null}
                    onChange={(option) => setRows(scope, 'preferredFormat', (option as any)?.value)}
                    aria-invalid={!!error}
                    aria-describedby={error ? `${id}-error` : `${id}-help`}
                />
            </FieldRow>
        )
    }
    // Without downloads, the Site decides the resolution; the profile only picks video or audio.
    const video = offered.includes('format_1080p') ? 'format_1080p' : offered.find((format) => VIDEO_FORMATS.has(format))
    const options = [
        ...(video ? [{value: video, label: 'Video'}] : []),
        {value: 'format_audio_only', label: PreferredFormatReg.getLabel('format_audio_only')},
    ]
    const topHeight = site.streamVideoHeights.length ? Math.max(...site.streamVideoHeights) : null
    return (
        <FieldRow
            id={id}
            label="Media Type"
            error={error}
            help={(
                <ReadMore summary={<span>Whether to stream video or audio from {name}.</span>}>
                    <p>VODLoft cannot control what format the video or audio that {name} provides will be in. Therefore, when Use Downloads
                        is disabled in streaming sources, you cannot select the exact video format you prefer.</p>
                    <p>VODLoft streams the best video {name} gives it up to 1080p{topHeight ? `: ${site.siteName} streams video at up to ${topHeight}p` : ''}.</p>
                </ReadMore>
            )}
        >
            <Select
                inputId={id}
                options={options}
                value={options.find((option) => (option.value === 'format_audio_only') === (value === 'format_audio_only')) ?? null}
                onChange={(option) => setRows(scope, 'preferredFormat', (option as any)?.value)}
                aria-invalid={!!error}
                aria-describedby={error ? `${id}-error` : `${id}-help`}
            />
        </FieldRow>
    )
}

function EpisodeTypesField({scope}: {scope: SiteFieldScope}) {
    const [row] = rowsOf(scope)
    const tags = siteOf(scope).episodeTags
    const id = fieldId(scope, 'epIdTypeList')
    const error = errorOf(scope, 'epIdTypeList')
    const options = tags.map((tag) => ({value: tag.key, label: tag.label}))
    const selected: string[] = row?.epIdTypeList ?? []
    const choose = (values: string[]) => {
        scope.onEpisodeTypesChanged()
        setRows(scope, 'epIdTypeList', values)
    }
    return (
        <FieldRow
            id={id}
            label={(
                <span style={{display: 'flex', justifyContent: 'space-between', alignItems: 'center'}}>
                    Episode types
                    <button type="button" className="btn btn-link" onClick={() => choose(options.map((option) => option.value))}>
                        Select all
                    </button>
                </span>
            )}
            error={error}
            help={(
                <ReadMore summary={<span>What episode types to stream</span>}>
                    <p>Select all episode types you want this profile to stream.</p>
                    {tags.map((tag) => <p key={tag.key}><b>{tag.label}</b>: {tag.help}.</p>)}
                    <p>Until you change this selection manually, VODLoft uses {tags.filter((tag) => tag.selectedByDefault).map((tag) => tag.label).join(' and ') || 'the usual types'} by default. When Use Downloads is enabled and a Download Profile for the same collection has the selected Preferred format, its episode types are used as the default instead.</p>
                </ReadMore>
            )}
        >
            <Select
                inputId={id}
                isMulti
                options={options}
                value={selected.map((value) => ({value, label: episodeTagLabel(tags, value)}))}
                onChange={(chosen) => choose((Array.isArray(chosen) ? chosen : []).map((option: {value: string}) => option.value))}
                closeMenuOnSelect={false}
                aria-invalid={!!error}
                aria-describedby={error ? `${id}-error` : `${id}-help`}
            />
        </FieldRow>
    )
}

function VideoOutputField({scope}: {scope: SiteFieldScope}) {
    const [row] = rowsOf(scope)
    const site = siteOf(scope)
    const id = fieldId(scope, 'videoOutputMode')
    const error = errorOf(scope, 'videoOutputMode')
    const options = RssVideoOutputModeReg.options.filter((option) => site.choices.videoOutputMode.includes(option.value))
    const ofOneSite = scope.rows.length === 1 && scope.options.sites.length > 1
    return (
        <FieldRow
            id={id}
            label="Video podcast output"
            error={error}
            help={(
                <ReadMore summary={<span>Choose how to serve video in your RSS feed depending on what your podcast player supports.</span>}>
                    {options.map((option) => (
                        <p key={option.value}>
                            <strong>{option.label}</strong> {site.videoOutputHelp[option.value] ?? RssVideoOutputModeReg.getHelp(option.value)}
                        </p>
                    ))}
                    {ofOneSite ? (
                        <p>
                            This only applies to the episodes from {site.siteName}. Podcast apps such as Pocket Casts choose
                            per episode how to play it, so a feed can mix outputs; an app that treats a whole feed as audio
                            or video may not.
                        </p>
                    ) : null}
                    <p>
                        The episode URLs in the RSS never change when a local download appears. The same VODLoft URL resolves to local media when available, and streams from the collection's site only when the profile permits that fallback.
                    </p>
                </ReadMore>
            )}
        >
            <Select
                inputId={id}
                options={options}
                value={options.find((option) => option.value === row?.videoOutputMode) ?? null}
                onChange={(option) => setRows(scope, 'videoOutputMode', (option as any)?.value)}
                isClearable={false}
                aria-invalid={!!error}
                aria-describedby={error ? `${id}-error` : `${id}-help`}
            />
        </FieldRow>
    )
}

function ExactMatchField({scope}: {scope: SiteFieldScope}) {
    const name = siteNamesIn(scope.rows.map((index) => scope.options.sites[index].siteName))
    return (
        <SwitchField
            scope={scope}
            name="preferExactMatch"
            label="Prefer Exact Match for Video Downloads"
            help={(
                <ReadMore summary={<span>Match downloaded episodes using strict rules.</span>}>
                    <p>
                        When this setting is <strong>enabled</strong>, if say, you have a 720p version downloaded but your preferred format is
                        1080p, instead of using the 720p version, VODLoft will stream from {name} directly (in whatever format it happens to provide).<br/>
                        When the setting is <strong>disabled</strong>, it tries to match your preferred format but will stream other video
                        formats from your downloaded files if they are the only ones available locally.
                    </p>
                    <p>
                        Obviously, no matter what this setting is set to, VODLoft will only consider video downloads when trying to match local
                        files to your video streaming request. Audio will never be send in the place of video merely because you had it downloaded.
                    </p>
                    <p>
                        <strong>Note:</strong> VODLoft cannot control what {name} provides. This preference only controls whether VODLoft accepts
                        a non-exact local video format before falling back to {name}. It does not guarantee that the stream {name} provides will be
                        in the exact format you prefer.
                    </p>
                </ReadMore>
            )}
        />
    )
}

function ProxyField({scope}: {scope: SiteFieldScope}) {
    const name = siteNamesIn(scope.rows.map((index) => scope.options.sites[index].siteName))
    const app = APPS[scope.mode]
    return (
        <SwitchField
            scope={scope}
            name="proxySourceStream"
            label="Proxy video through VODLoft"
            help={(
                <ReadMore summary={<span>Pass video from {name} through VODLoft, instead of letting your {app} fetch it straight from {name}.</span>}>
                    <p>
                        This is on by default, because it plays most reliably: when {name} refuses a link, VODLoft
                        looks the video up again before your {app} notices. It does add bandwidth overhead: every
                        video you watch is downloaded by your VODLoft server and uploaded again to your {app}.
                    </p>
                    <p>
                        When it is off, your {app} still asks VODLoft for each part of the video, and VODLoft
                        sends it on to {name} with a link that has not expired yet. The video itself then comes
                        straight from {name}.
                    </p>
                    <p>
                        This only applies to video streamed from {name}. Downloaded video always comes from VODLoft.
                    </p>
                </ReadMore>
            )}
        />
    )
}

function LiveField({scope}: {scope: SiteFieldScope}) {
    const [row] = rowsOf(scope)
    const name = siteNamesIn(scope.rows.map((index) => scope.options.sites[index].siteName))
    const app = APPS[scope.mode]
    return (
        <SwitchField
            scope={scope}
            name="streamLiveEpisodes"
            label="Stream live episodes"
            help={(
                <ReadMore summary={<span>Include matching episodes while they are live.</span>}>
                    <p>
                        With this setting enabled, you can view even episodes that are currently live at {name} straight in your {app}!
                    </p>
                    <p>
                        Live episodes still have to match this Stream Profile&apos;s episode-type filter in order to show up.
                    </p>
                    {row && !row.useSourceStream && (
                        <>
                            <p>
                                Even though streaming from {name} is disabled for this stream profile, streaming live episodes from {name}
                                still works. VODLoft even provides a clean handoff to the downloaded HLS file after the episode is no longer
                                live: it waits for the download to finish first, and only then switches to streaming from your local file.
                                Your {app} should not even notice this switch!
                            </p>
                            <p>
                                <strong>Note:</strong> The profile does check whether the episode in question, when no longer live, will be
                                downloaded by your download profiles as HLS. If not, the episode is not considered part of this
                                downloads-only profile and will also not be included as a live episode.
                            </p>
                        </>
                    )}
                    <p>
                        <strong>Note:</strong> live video only works if your {app} supports playing HLS video.
                        A live episode has no length yet, so your {app} may show its progress oddly.
                    </p>
                </ReadMore>
            )}
        />
    )
}

const FIELDS: Record<StreamSiteSetting, (props: {scope: SiteFieldScope}) => ReactNode> = {
    sources: SourcesField,
    preferredFormat: PreferredFormatField,
    epIdTypeList: EpisodeTypesField,
    preferExactMatch: ExactMatchField,
    videoOutputMode: VideoOutputField,
    proxySourceStream: ProxyField,
    streamLiveEpisodes: LiveField,
}

/** The Site-dependent settings in `settings` that show for the scope's rows, in the form's order. */
export function SiteSettingFields({scope, settings}: {scope: SiteFieldScope; settings: readonly StreamSiteSetting[]}) {
    return (
        <>
            {STREAM_SITE_SETTINGS.filter((setting) => settings.includes(setting) && showsSetting(scope, setting)).map((setting) => {
                const Field = FIELDS[setting]
                return <Field key={setting} scope={scope}/>
            })}
        </>
    )
}

/** Keeps one row's values to what they can be together: no video output for audio, an output the Site has for video,
 *  and live episodes only where the row can play them. */
export function fitRow(mode: SiteFieldsMode, site: StreamSiteOptions, row: StreamSiteSettings): Partial<StreamSiteSettings> {
    const changes: Partial<StreamSiteSettings> = {}
    if (mode === 'rss') {
        const outputs = site.choices.videoOutputMode
        if (!isVideo(row)) {
            if (row.videoOutputMode != null) changes.videoOutputMode = null
        } else if (row.videoOutputMode == null || !outputs.includes(row.videoOutputMode)) {
            const instead = row.videoOutputMode ? MP4_FOR_HLS[row.videoOutputMode] : undefined
            changes.videoOutputMode = instead && outputs.includes(instead) ? instead : (outputs.includes('audio_hls') ? 'audio_hls' : outputs[0] ?? null)
        }
    }
    if (row.streamLiveEpisodes && !offersLive(mode, site, {...row, ...changes})) changes.streamLiveEpisodes = false
    return changes
}

/** Where each Site-dependent setting shows: once above the Site sections, or in the sections of some Sites. A setting
 *  the backend shares but whose rows hold different values, such as after a bulk edit, shows per Site instead, so the
 *  form never hides a difference. */
export function settingPlaces(options: StreamProfileSiteOptions, split: ReadonlySet<StreamSiteSetting>) {
    const shared: StreamSiteSetting[] = []
    const bySite: StreamSiteSetting[][] = options.sites.map(() => [])
    for (const setting of STREAM_SITE_SETTINGS) {
        const place = options.layout[setting]
        if (place.shared && !split.has(setting)) {
            shared.push(setting)
            continue
        }
        options.sites.forEach((site, index) => {
            const inSection = place.shared ? site.choices[setting].length > 1 : place.siteKeys.includes(site.siteKey)
            if (inSection) bySite[index].push(setting)
        })
    }
    return {shared, bySite}
}

/** The shared settings whose rows hold different values. */
export function differingSettings(options: StreamProfileSiteOptions, rows: StreamSiteSettings[]): Set<StreamSiteSetting> {
    const valueOf = (row: StreamSiteSettings, setting: StreamSiteSetting) => JSON.stringify(
        setting === 'sources' ? [row.useDownloads, row.useSourceStream] : row[setting],
    )
    return new Set(STREAM_SITE_SETTINGS.filter((setting) => (
        options.layout[setting].shared && new Set(rows.map((row) => valueOf(row, setting))).size > 1
    )))
}

/** One line of what a Site's row does, shown while its section is folded. */
export function siteSummary(mode: SiteFieldsMode, site: StreamSiteOptions, row: StreamSiteSettings): string {
    const parts: string[] = []
    if (mode !== 'webdav') {
        parts.push(row.useDownloads && row.useSourceStream
            ? `Downloads and ${site.siteName} stream`
            : row.useSourceStream ? `${site.siteName} stream` : 'Downloads')
    }
    parts.push(PreferredFormatReg.getLabelLoose(row.preferredFormat))
    if (mode === 'rss' && row.videoOutputMode) parts.push(RssVideoOutputModeReg.getLabelLoose(row.videoOutputMode))
    if (row.streamLiveEpisodes) parts.push('live')
    return parts.join(' · ')
}
