import {Fragment, type ReactNode, useEffect, useMemo, useRef} from 'react'
import {Controller, UseFormReturn} from 'react-hook-form'
import Switch from 'react-switch'
import ReadMore from '../../utils/ReadMore'
import {SourceFeature, sourceHas} from '../../types/schemas/source'
import RssStreamProfileForm from './RssStreamProfileForm'
import IptvStreamProfileForm from './IptvStreamProfileForm'
import WebdavStreamProfileForm from './WebdavStreamProfileForm'
import type {StreamProfileReadView} from '../../types/schemas/stream_profile_base'
import StreamProfileAdvisory, {type StreamDownloadProfileDefault} from './StreamProfileAdvisory'
import LocalMediaProfileSection from '../LocalMediaProfile/LocalMediaProfileSection'
import SiteIcon from '../common/SiteIcon'
import './StreamSiteSections.css'
import {useCollectionSeasons, useCollections, useSourceLookup, useStreamScopeSites, useStreamSiteOptions} from '../../lib/queries'
import WhichEpisodes from '../DownloadProfile/WhichEpisodes'
import {collectionWords} from '../../lib/collectionWords'
import StreamProfileScopeField from './StreamProfileScopeField'
import type {StreamProfileScope} from '../../types/schemas/stream_profile_fields'
import {IptvBetweenLiveEpisodesReg, WebdavSeasonFoldersReg} from '../../types/stream_profile'
import type {
    StreamProfileSiteOptions,
    StreamSiteOptions,
    StreamSiteSetting,
    StreamSiteSettings,
    StreamSiteSettingsRead,
} from '../../types/schemas/stream_profile_site'
import {
    differingSettings,
    fitRow,
    type SiteFieldScope,
    SiteSettingFields,
    settingPlaces,
    showsSetting,
    siteNamesIn,
    siteSummary,
    VIDEO_FORMATS,
} from './StreamSiteFields'

export type StreamProfileMode = 'rss' | 'iptv' | 'webdav' | 'base'

export type {StreamDownloadProfileDefault} from './StreamProfileAdvisory'

function sameEpisodeTypes(a: readonly string[], b: readonly string[]) {
    return a.length === b.length && a.every((value) => b.includes(value))
}

/** A row of the form's `sites` from what the Site starts with, in the fields this type of profile has. */
function formRow(mode: StreamProfileMode, defaults: StreamSiteSettingsRead, overrides?: Partial<StreamSiteSettings>): StreamSiteSettings {
    const {videoOutputMode, ...row} = {...defaults, ...overrides}
    if (mode === 'rss') return {...row, videoOutputMode: videoOutputMode ?? null} as StreamSiteSettings
    if (mode === 'webdav') return {...row, useDownloads: true, useSourceStream: false, streamLiveEpisodes: false} as StreamSiteSettings
    return row as StreamSiteSettings
}

type Props = {
    form: UseFormReturn<any>
    mode: StreamProfileMode
    collectionRoot?: boolean
    isCreating?: boolean
    onRegenerateToken?: () => void | Promise<void>
    regeneratingToken?: boolean
    downloadProfileDefaults?: StreamDownloadProfileDefault[]
    episodeTypesManuallyChanged?: boolean
    onEpisodeTypesManuallyChanged?: () => void
    /** The profile is sent with the collection being added, and covers that collection alone. */
    newCollection?: boolean
    /** That collection, once it is saved. */
    collectionSlug?: string
    /** The title of a collection that is not saved yet, which the profile is named after. */
    collectionTitle?: string
    /** The Source of a collection that is not saved yet. A profile sent with its new collection covers it alone. */
    sourceKey?: string
    /** The link of a collection that is not saved yet. */
    collectionUrl?: string
    /** The type of a collection that is not saved yet, which names its episodes. */
    collectionType?: string
    /** Values a new Site's settings start with instead of the Site's own, where they apply, such as downloads only. */
    siteOverrides?: Partial<StreamSiteSettings>
    canOpenDownloadProfiles?: boolean
    /** The profile as it is saved, for the addresses an app subscribes to. */
    saved?: StreamProfileReadView['streamProfileImpl']
}

export default function StreamProfileForm({
    form,
    mode,
    collectionRoot,
    isCreating,
    onRegenerateToken,
    regeneratingToken,
    downloadProfileDefaults,
    episodeTypesManuallyChanged,
    onEpisodeTypesManuallyChanged,
    newCollection = false,
    collectionSlug: newCollectionSlug,
    collectionTitle,
    sourceKey,
    collectionUrl,
    collectionType,
    siteOverrides,
    canOpenDownloadProfiles = true,
    saved,
}: Props) {
    const {control, formState: {errors}, getValues, register, setValue, watch} = form
    collectionRoot ??= true
    const siteMode = mode === 'base' ? 'rss' : mode

    // A profile sent with the collection it is added with covers that collection alone; any other picks what it covers.
    const linked = newCollection
    const profileScope = (watch('scope') ?? 'collection') as StreamProfileScope
    const collectionIds = (watch('collectionIds') ?? []) as number[]
    const siteKey = (watch('siteKey') ?? null) as string | null
    const filters = (watch('filters') ?? []) as unknown[]

    // What each Site of the episodes the profile covers offers, such as a YouTube playlist's and a Vimeo showcase's.
    // A collection that is not saved yet is told by the link it is added from.
    const {data: collections} = useCollections()
    const sources = useSourceLookup()
    const collection = linked
        ? newCollectionSlug ? collections?.find((item) => item.slug === newCollectionSlug) : undefined
        : profileScope === 'collection' && collectionIds.length === 1
            ? collections?.find((item) => item.id === collectionIds[0])
            : undefined
    const collectionSlug = collection?.slug
    const byLink = linked && !collection
    const {data: siteOptions} = useStreamSiteOptions({
        type: siteMode,
        scope: linked ? 'collection' : profileScope,
        collectionIds: linked ? (collection ? [collection.id] : []) : collectionIds,
        siteKey,
        profileId: saved?.id,
        sourceKey: byLink ? sourceKey : undefined,
        url: byLink ? collectionUrl : undefined,
        collectionType,
    })
    const {data: seasons} = useCollectionSeasons(collectionSlug)
    const {data: scopeSites} = useStreamScopeSites(profileScope === 'site')
    const words = collectionWords(collection?.type ?? collectionType ?? null)
    const streamSource = sources.get(collection?.sourceKey ?? sourceKey ?? '')
    // A Source that streams from the video's page, such as yt-dlp, streams the page's own MP4; others build it from HLS first.
    const streamsMp4Directly = !!streamSource && sourceHas(streamSource, SourceFeature.PAGE_STREAMS)

    const sites = (watch('sites') ?? []) as StreamSiteSettings[]
    const rowsMatch = !!siteOptions && sites.length === siteOptions.sites.length
        && siteOptions.sites.every((site, index) => sites[index]?.siteKey === site.siteKey)

    // One row per Site of the collection, in its order: the row the form already has for a Site, or what the Site
    // starts with, such as for a Site whose first link came after the profile was saved.
    const siteKeys = sites.map((row) => row?.siteKey).join(' ')
    useEffect(() => {
        if (!siteOptions || rowsMatch) return
        const current = (getValues('sites') ?? []) as StreamSiteSettings[]
        setValue('sites', siteOptions.sites.map((site) => (
            current.find((row) => row?.siteKey === site.siteKey) ?? formRow(mode, site.defaults, siteOverrides)
        )), {shouldDirty: false})
    }, [siteOptions, rowsMatch, siteKeys, getValues, setValue, mode, siteOverrides])

    // Each row keeps to what its values can be together, such as no video output for audio.
    useEffect(() => {
        if (!siteOptions || !rowsMatch) return
        siteOptions.sites.forEach((site, index) => {
            for (const [name, value] of Object.entries(fitRow(siteMode, site, sites[index]))) {
                setValue(`sites.${index}.${name}`, value, {shouldDirty: true, shouldValidate: true})
            }
        })
    }, [siteOptions, rowsMatch, sites, siteMode, setValue])

    // Where each setting goes is decided once the rows are there, and kept while the form is open, so a field
    // doesn't move between the sections while the user edits it.
    const split = useRef<{options?: StreamProfileSiteOptions; settings: Set<StreamSiteSetting>}>({settings: new Set()})
    if (siteOptions && rowsMatch && split.current.options !== siteOptions) {
        split.current = {options: siteOptions, settings: differingSettings(siteOptions, sites)}
    }
    const places = siteOptions ? settingPlaces(siteOptions, split.current.settings) : undefined

    const markAutomaticTypesChanged = useAutomaticEpisodeTypes({
        form, siteOptions, rowsMatch, sites, isCreating, downloadProfileDefaults, episodeTypesManuallyChanged,
    })
    const markEpisodeTypesManuallyChanged = () => {
        markAutomaticTypesChanged()
        if (episodeTypesManuallyChanged !== true) onEpisodeTypesManuallyChanged?.()
    }

    // A profile of one collection is named after it until the user names it.
    const suggestedTitle = collectionTitle ?? collection?.title
    const lastSuggestedTitle = useRef<string | undefined>(undefined)
    useEffect(() => {
        if (!suggestedTitle) return
        const currentTitle = (getValues('title') || '') as string
        if (!currentTitle || currentTitle === lastSuggestedTitle.current) {
            setValue('title', suggestedTitle, {shouldDirty: false, shouldValidate: true})
        }
        lastSuggestedTitle.current = suggestedTitle
    }, [getValues, setValue, suggestedTitle])

    const siteNames = siteNamesIn(siteOptions?.sites.map((site) => site.siteName) ?? [])
    const scope = (rows: number[]): SiteFieldScope => ({
        form, mode: siteMode, options: siteOptions!, rows, onEpisodeTypesChanged: markEpisodeTypesManuallyChanged,
    })
    const allRows = siteOptions?.sites.map((_site, index) => index) ?? []
    const ready = !!siteOptions && rowsMatch && !!places
    const several = (siteOptions?.sites.length ?? 0) > 1
    const sections = ready ? siteOptions.sites
        .map((site, index) => ({site, index, settings: places.bySite[index]}))
        .filter(({index, settings}) => settings.some((setting) => showsSetting(scope([index]), setting))) : []
    const savedKeys = saved ? new Set(saved.sites.map((row) => row.siteKey)) : undefined

    const advisory = (index: number) => {
        if (mode !== 'rss' && mode !== 'webdav') return null
        const site = siteOptions!.sites[index]
        const row = sites[index]
        const setRow = (name: string, value: boolean) => setValue(`sites.${index}.${name}`, value, {shouldDirty: true, shouldValidate: true})
        return (
            <StreamProfileAdvisory
                key={`advisory-${site.siteKey}`}
                mode={mode}
                preferredFormat={row.preferredFormat}
                videoOutputMode={row.videoOutputMode}
                useDownloads={!!row.useDownloads}
                useSourceStream={!!row.useSourceStream}
                streamsMp4Directly={streamsMp4Directly}
                streamLiveEpisodes={!!row.streamLiveEpisodes}
                selectedEpisodeTypes={row.epIdTypeList ?? []}
                downloadProfileDefaults={downloadProfileDefaults}
                collectionSlug={collectionSlug}
                canOpenDownloadProfiles={canOpenDownloadProfiles}
                sourceName={site.siteName}
                canStreamFromSource={site.choices.sources.includes('stream')}
                hlsDownloads={site.downloads.hlsBundle}
                onEnableSourceStream={() => setRow('useSourceStream', true)}
                onEnableDownloads={() => setRow('useDownloads', true)}
                onDisableDwStream={() => {
                    // Without the Site's stream the feed can only serve downloads, so turn those on with it.
                    setRow('useSourceStream', false)
                    setRow('useDownloads', true)
                }}
            />
        )
    }
    const inSection = new Set(sections.map(({index}) => index))

    const title = (watch('title') ?? '') as string
    const enabled = !!watch('enableProfile')
    const one = linked || profileScope === 'collection'
    // A profile of one collection names its feed, channel or show folder; another only itself.
    const titleLabel = one && mode === 'webdav' ? 'Folder name' : one && mode === 'iptv' ? 'Channel name' : 'Title'
    const titleHelp = !one
        ? 'The name of the profile. Each collection keeps its own name in the ' + (mode === 'iptv' ? 'channel list.' : mode === 'webdav' ? 'share.' : 'feed.')
        : mode === 'webdav' ? 'The show\'s folder in the share, and the name in front of each episode.' : undefined
    const coverage = linked ? (collectionTitle ?? 'This collection') : profileScope === 'collection' ? (collection?.title ?? 'No collection yet')
        : profileScope === 'collections' ? `${collectionIds.length} ${collectionIds.length === 1 ? 'collection' : 'collections'}`
            : profileScope === 'all' ? 'Every collection'
                : `Everything from ${scopeSites?.find((site) => site.key === siteKey)?.name ?? 'a Site'}`
    const filterCount = filters.length
    const typeSummary = mode === 'iptv'
        ? `Channel ${watch('channelNumber') ?? 'next free number'} · ${IptvBetweenLiveEpisodesReg.getLabelLoose(watch('betweenLiveEpisodes') ?? '')}`
        : mode === 'webdav'
            ? `${WebdavSeasonFoldersReg.getLabelLoose(watch('seasonFolders') ?? '')} · up to ${watch('maxItems') || 'all'} episodes`
            : `Up to ${watch('maxItems') || 'all'} episodes`
    const signInSummary = mode !== 'base' && watch('requireSignIn') ? ` · signs in as ${watch('signInUsername') || '…'}` : ''

    return (
        <>
            {collectionRoot && errors.root && (
                <div className="form-error-card" role="alert" aria-live="polite">
                    {String(errors.root.message)}
                </div>
            )}

            <LocalMediaProfileSection
                form={form} title="Profile" description="Its name, and which collections it streams"
                summary={`${title || 'No title yet'} · ${coverage}${enabled ? '' : ' · off'}`}
                fields={['title', 'enableProfile', 'scope', 'collectionIds', 'siteKey']} defaultOpen
            >
                {linked ? null : <StreamProfileScopeField form={form} mode={mode}/>}

                <div className="form-row">
                    <label htmlFor="stream-profile-title">{titleLabel}</label>
                    <input
                        id="stream-profile-title"
                        className="input"
                        type="text"
                        {...register('title')}
                        aria-invalid={!!errors.title}
                        aria-describedby={errors.title
                            ? 'stream-profile-title-error'
                            : titleHelp ? 'stream-profile-title-help' : undefined}
                    />
                    {errors.title && (
                        <div id="stream-profile-title-error" className="error" role="alert" aria-live="polite">
                            {String(errors.title.message)}
                        </div>
                    )}
                    {titleHelp ? <div className="help" id="stream-profile-title-help">{titleHelp}</div> : null}
                </div>

                <div className="form-row">
                    <label htmlFor="enable-profile">Enable streaming</label>
                    <Controller
                        control={control}
                        name="enableProfile"
                        render={({field}) => (
                            <Switch
                                id="enable-profile"
                                checked={!!field.value}
                                onChange={(checked) => field.onChange(checked)}
                                onColor="#0ea5e9"
                                offColor="#d1d5db"
                                uncheckedIcon={false}
                                checkedIcon={false}
                                aria-invalid={!!errors.enableProfile}
                                aria-describedby={errors.enableProfile ? 'enable-profile-errors' : 'enable-profile-help'}
                            />
                        )}
                    />
                    {errors.enableProfile && (
                        <div id="enable-profile-errors" className="error" role="alert" aria-live="polite">
                            {String(errors.enableProfile.message)}
                        </div>
                    )}
                    <div className="help" id="enable-profile-help">
                        <ReadMore summary={<span>Enable streaming the content from VODLoft.</span>}>
                            <p>When enabled, this stream profile will do its job and open your chosen stream.</p>
                            <p>You can disable it if you want to retain all the stream profile settings but for whatever reason do not want
                                the streaming enabled.</p>
                        </ReadMore>
                    </div>
                </div>
            </LocalMediaProfileSection>

            <LocalMediaProfileSection
                form={form} title="Which episodes" description={`Which ${words.episode.plural} the profile offers`}
                summary={filterCount ? `${filterCount} ${filterCount === 1 ? 'filter' : 'filters'}` : `Every ${words.episode.singular}`}
                fields={['filters']} defaultOpen={filterCount > 0}
            >
                <WhichEpisodes
                    form={form}
                    purpose="stream"
                    seasons={one ? seasons ?? [] : []}
                    collectionId={collection?.id}
                    words={words}
                />
                {errors.filters && !Array.isArray(errors.filters) && (
                    <div className="error" role="alert" aria-live="polite">{String(errors.filters.message)}</div>
                )}
            </LocalMediaProfileSection>

            <LocalMediaProfileSection
                form={form} title="Streaming" description={several ? `What the profile streams of ${siteNames}` : 'What the profile streams'}
                summary={siteOptions ? (siteNames || 'No episodes yet') : 'Choose what the profile covers first'}
                fields={['sites']} defaultOpen={!!isCreating}
            >
                {!siteOptions && !linked && (profileScope === 'site' ? !siteKey : profileScope !== 'all' && !collectionIds.length) ? (
                    <p className="help">Choose what the profile covers first: its settings depend on the Sites of those episodes.</p>
                ) : null}
                {siteOptions?.note && !sections.length ? <p className="help">{siteOptions.note}</p> : null}
                {siteOptions && !siteOptions.sites.length ? (
                    <p className="help">The profile covers no episodes yet. Each Site&apos;s settings appear here once it does.</p>
                ) : null}
                {ready ? (
                    <>
                        <SiteSettingFields scope={scope(allRows)} settings={places.shared}/>
                        {several && places.shared.some((setting) => showsSetting(scope(allRows), setting)) ? (
                            <p className="help">The settings above apply to {siteNames}.</p>
                        ) : null}
                        {allRows.filter((index) => !inSection.has(index)).map((index) => <Fragment key={index}>{advisory(index)}</Fragment>)}
                    </>
                ) : null}
            </LocalMediaProfileSection>

            {sections.map(({site, index, settings}) => (
                <SiteSection
                    key={site.siteKey}
                    form={form}
                    mode={siteMode}
                    site={site}
                    index={index}
                    row={sites[index]}
                    isNew={!!savedKeys && !savedKeys.has(site.siteKey)}
                >
                    <SiteSettingFields scope={scope([index])} settings={settings}/>
                    {advisory(index)}
                </SiteSection>
            ))}

            <LocalMediaProfileSection
                form={form}
                title={mode === 'iptv' ? 'Channels' : mode === 'webdav' ? 'Share' : 'Feed'}
                description={mode === 'iptv'
                    ? 'Where the channels go in your TV app, and their addresses'
                    : mode === 'webdav' ? 'How the shows are laid out, and the share\'s address' : 'How long the feed is, and its address'}
                summary={typeSummary + signInSummary}
                fields={['maxItems', 'feedUrl', 'channelNumber', 'channelGroup', 'betweenLiveEpisodes', 'catchUpDays', 'listEpisodes',
                    'seasonFolders', 'metadataFiles', 'episodeExtras', 'requireSignIn', 'signInUsername']}
                defaultOpen={!isCreating}
            >
                {mode === 'iptv' && (
                    <IptvStreamProfileForm
                        form={form}
                        isCreating={isCreating}
                        saved={saved?.type === 'iptv' ? saved : undefined}
                        onRegenerateToken={onRegenerateToken}
                        regeneratingToken={regeneratingToken}
                        siteName={several || !one ? 'the Site of each collection' : siteNames || 'its site'}
                        severalChannels={!one}
                    />
                )}
                {mode === 'webdav' && (
                    <WebdavStreamProfileForm
                        form={form}
                        isCreating={isCreating}
                        saved={saved?.type === 'webdav' ? saved : undefined}
                        onRegenerateToken={onRegenerateToken}
                        regeneratingToken={regeneratingToken}
                    />
                )}
                {mode === 'rss' ? (
                    <RssStreamProfileForm
                        form={form}
                        isCreating={isCreating}
                        saved={saved?.type === 'rss' ? saved : undefined}
                        onRegenerateToken={onRegenerateToken}
                        regeneratingToken={regeneratingToken}
                    />
                ) : undefined}
            </LocalMediaProfileSection>
        </>
    )
}

function SiteSection({form, mode, site, index, row, isNew, children}: {
    form: UseFormReturn<any>
    mode: 'rss' | 'iptv' | 'webdav'
    site: StreamSiteOptions
    index: number
    row: StreamSiteSettings
    isNew: boolean
    children: ReactNode
}) {
    return (
        <LocalMediaProfileSection
            form={form}
            title={(
                <span className="stream-site-title">
                    <SiteIcon site={{icon: site.siteIcon, initials: site.siteInitials}}/>
                    {site.siteName}
                    {isNew ? <span className="badge stream-site-new">New Site</span> : null}
                </span>
            )}
            description={`What this profile does with the episodes from ${site.siteName}.`}
            summary={siteSummary(mode, site, row)}
            fields={[`sites.${index}`]}
            defaultOpen
        >
            {isNew ? (
                <p className="help">
                    A link of {site.siteName} was added after this profile was saved. Its episodes use these settings
                    until you save.
                </p>
            ) : null}
            {children}
        </LocalMediaProfileSection>
    )
}

/** Until the user picks episode types, each Site's row offers the types a Download Profile of the collection with the
 *  row's format downloads, or else the Site's usual types. */
function useAutomaticEpisodeTypes({form, siteOptions, rowsMatch, sites, isCreating, downloadProfileDefaults, episodeTypesManuallyChanged}: {
    form: UseFormReturn<any>
    siteOptions?: StreamProfileSiteOptions
    rowsMatch: boolean
    sites: StreamSiteSettings[]
    isCreating?: boolean
    downloadProfileDefaults?: StreamDownloadProfileDefault[]
    episodeTypesManuallyChanged?: boolean
}) {
    const manual = useRef(false)
    const initialized = useRef(false)
    const automatic = useMemo(() => {
        if (!siteOptions || !rowsMatch) return undefined
        return siteOptions.sites.map((site, index) => automaticTypes(site, sites[index], downloadProfileDefaults))
    }, [siteOptions, rowsMatch, sites, downloadProfileDefaults])
    const ready = !!automatic && (!sites.some((row) => row.useDownloads) || downloadProfileDefaults !== undefined)

    useEffect(() => {
        if (!ready || !automatic) return
        if (!initialized.current) {
            initialized.current = true
            // A saved profile whose types differ from what VODLoft would pick has types the user chose.
            if (!isCreating && sites.some((row, index) => !sameEpisodeTypes(row.epIdTypeList ?? [], automatic[index]))) {
                manual.current = true
            }
        }
        if (episodeTypesManuallyChanged === true || manual.current) return
        sites.forEach((row, index) => {
            if (!sameEpisodeTypes(row.epIdTypeList ?? [], automatic[index])) {
                form.setValue(`sites.${index}.epIdTypeList`, automatic[index], {shouldDirty: false, shouldValidate: true})
            }
        })
    }, [ready, automatic, sites, isCreating, episodeTypesManuallyChanged, form])

    // Types the user picks are kept from then on.
    return () => {
        manual.current = true
    }
}

function automaticTypes(site: StreamSiteOptions, row: StreamSiteSettings, profiles?: StreamDownloadProfileDefault[]): string[] {
    const keys = site.episodeTags.map((tag) => tag.key)
    const usual = site.episodeTags.filter((tag) => tag.selectedByDefault).map((tag) => tag.key)
    if (row.useDownloads && profiles) {
        const candidates = profiles.filter((profile) => profile.enabled !== false)
        const matching = row.videoOutputMode === 'audio_hls'
            ? candidates.find((profile) => profile.preferredFormat === 'format_hls')
            : row.videoOutputMode === 'audio_mp4'
                ? candidates.find((profile) => VIDEO_FORMATS.has(profile.preferredFormat))
                : candidates.find((profile) => profile.preferredFormat === row.preferredFormat)
        if (matching) {
            const types = (matching.episodeTypes ?? keys).filter((key) => keys.includes(key))
            if (types.length) return types
        }
    }
    return usual.length ? usual : keys.slice(0, 1)
}
