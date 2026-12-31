import {useCallback, useMemo, useRef, useState} from 'react'
import {can} from '../lib/access'
import {useQueryClient} from '@tanstack/react-query'
import {toast} from '../lib/toast'
import {type StreamProfileTableFilters, useStreamProfileSites, useStreamProfilesTable} from '../lib/queries'
import ProfileTableFilters, {FORMAT_OPTIONS, STATUS_OPTIONS} from '../components/common/ProfileTableFilters'
import {ChipFilter} from '../components/common/FilterBar'
import {updateLazyCollectionEntities} from '../lib/lazyCollection'
import LoadMore from '../components/common/LoadMore'
import {StreamProfileReadView} from '../types/schemas/stream_profile_base'
import DataTable, {Column} from '../components/DataTable/DataTable'
import ConfirmDeleteDialog, {ConfirmDeleteDialogRef} from '../components/ConfirmDeleteDialog/ConfirmDeleteDialog'
import {PreferredFormatReg} from "../types/local_media_profile";
import PageHeader from '../components/common/PageHeader'
import PageSubtitle from "../components/common/PageSubtitle";
import ProfileEnabledSwitch from '../components/common/ProfileEnabledSwitch'
import {STREAM_PROFILE_TYPES, streamProfileUpdate} from '../components/StreamProfile/streamProfileTypes'
import {faIcon} from '../icons/faIcon'
import {apiUrl} from '../lib/api'
import {useBulkSelection} from '../components/ProfileBulkEdit/useBulkSelection'
import {ProfileTableActions, SelectAll} from '../components/ProfileBulkEdit/BulkEditControls'
import ProfileBulkEdit, {tableSelection} from '../components/ProfileBulkEdit/ProfileBulkEdit'
import type {BulkFieldSpec} from '../components/ProfileBulkEdit/BulkChangeDialog'
import {useDocumentTitle} from '../lib/useDocumentTitle'

const BULK_FIELDS: BulkFieldSpec[] = [
    {key: 'enableProfile', label: 'Enabled', kind: 'switch', defaultValue: true},
    {key: 'useDownloads', label: 'Stream downloads', kind: 'switch', defaultValue: true},
    {key: 'useSourceStream', label: 'Stream directly from the site', kind: 'switch', defaultValue: true},
    {key: 'maxItems', label: 'Episodes in the feed', kind: 'number', defaultValue: 100, min: 0, help: '0 puts every episode in the feed.'},
    {key: 'proxySourceStream', label: 'Stream through VODLoft', kind: 'switch', defaultValue: true},
    {key: 'streamLiveEpisodes', label: 'Live episodes', kind: 'switch', defaultValue: true},
]

/** One value for the whole profile when every Site has it, and "Mixed" when its Sites differ. */
function acrossSites<T>(profile: StreamProfileReadView, valueOf: (site: StreamProfileReadView['sites'][number]) => T, show: (value: T) => string) {
    const values = [...new Set(profile.sites.map(valueOf))]
    return values.length === 1 ? show(values[0]) : values.length ? 'Mixed' : ''
}

const STREAMS_FROM_OPTIONS = [
    {value: 'downloads', label: 'Downloads'},
    {value: 'source', label: 'Direct from Site'},
]

export default function StreamProfilesPage() {
    useDocumentTitle('Stream Profiles')
    const queryClient = useQueryClient()

    const [filters, setFilters] = useState<StreamProfileTableFilters>({})
    const table = useStreamProfilesTable(filters)
    const {data: sites} = useStreamProfileSites()
    const siteOptions = (sites ?? []).map((site) => ({value: site.key, label: site.name}))
    const activeCount = [filters.site, filters.status, filters.streamsFrom, filters.format].filter((value) => value?.length).length
    const onSearch = useCallback((search: string) => setFilters((current) => ({...current, search})), [])

    const canManage = can('stream_profiles')
    const selection = useBulkSelection('streamProfilesView', 'stream-profiles/as-view', filters)
    const names = useMemo(
        () => new Map(table.items.map((profile) => [profile.id, profile.streamProfileImpl.effectiveTitle])),
        [table.items],
    )

    const confirmRef = useRef<ConfirmDeleteDialogRef>(null)

    const setProfileEnabled = useCallback(async (profile: StreamProfileReadView, enableProfile: boolean) => {
        try {
            const body = {...streamProfileUpdate(profile.streamProfileImpl), enableProfile}
            const response = await fetch(`${apiUrl()}/${STREAM_PROFILE_TYPES[profile.type].endpoint}/${profile.id}`, {
                method: 'PATCH',
                headers: {'Content-Type': 'application/json'},
                credentials: 'include',
                body: JSON.stringify(body),
            })
            if (!response.ok) throw new Error(`Failed to update stream profile (${response.status})`)

            updateLazyCollectionEntities<StreamProfileReadView>(queryClient, ['streamProfilesView'], (item) => (
                item.id === profile.id && item.type === profile.type ? {...item, enableProfile} : item
            ))

            await queryClient.invalidateQueries({queryKey: ['streamProfilesView']})
        } catch (updateError) {
            toast.error(`Failed to ${enableProfile ? 'enable' : 'disable'} stream profile`)
            throw updateError
        }
    }, [queryClient])

    const columns: Column<StreamProfileReadView>[] = [
        {
            header: 'Title',
            accessor: (p) => p.streamProfileImpl.effectiveTitle,
            mobileHidden: true,
        },
        {
            header: 'Covers',
            accessor: (p) => coverage(p, (key) => sites?.find((site) => site.key === key)?.name ?? key),
        },
        {
            header: 'Preferred Format',
            accessor: (p) => acrossSites(p, (site) => site.preferredFormat, (format) => PreferredFormatReg.getLabelLoose(format)),
        },
        {
            header: 'Type',
            accessor: (p) => STREAM_PROFILE_TYPES[p.type].label,
        },
        {
            header: 'Stream Downloads',
            accessor: (p) => acrossSites(p, (site) => site.useDownloads, (on) => (on ? '✓' : '✕')),
            align: 'center',
        },
        {
            header: 'Direct from Site',
            accessor: (p) => acrossSites(p, (site) => site.useSourceStream, (on) => (on ? '✓' : '✕')),
            align: 'center',
        },
        {
            header: 'Enabled',
            cell: (p) => (
                <ProfileEnabledSwitch
                    checked={p.enableProfile}
                    ariaLabel={`Stream profile for ${p.streamProfileImpl.effectiveTitle}`}
                    onChange={(checked) => setProfileEnabled(p, checked)}
                />
            ),
            align: 'center',
            sticky: 'right',
        },
    ]

    return (
        <section className="view" aria-labelledby="stream-profiles-title">
            <PageHeader
                title="Stream Profiles"
                titleId="stream-profiles-title"
                subtitle={(
                    <PageSubtitle summary={<>Control how VODLoft streams your collections.</>}>
                        <p>Stream Profiles stream your collections as a podcast feed (RSS), as TV channels (IPTV) or as a
                            network folder of shows (WebDAV), from the files you downloaded or straight from their Site.</p>
                        <p>A profile covers one collection, the collections you choose, every collection, or everything
                            from one Site. Use several profiles to fit different listening or viewing needs.</p>
                    </PageSubtitle>
                )}
                actions={canManage && <ProfileTableActions selection={selection} addTo="/add-stream-profile" addLabel="Add stream profile"/>}
            />

            <ProfileTableFilters
                search={filters.search ?? ''}
                onSearch={onSearch}
                searchPlaceholder="Search stream profiles"
                total={table.total}
                loading={table.isLoading}
                activeCount={activeCount}
                onReset={() => setFilters({})}
                leading={<SelectAll selection={selection} filtered={activeCount > 0 || !!filters.search}/>}
            >
                <ChipFilter label="Site" options={siteOptions} selected={filters.site ?? []} onChange={(site) => setFilters((current) => ({...current, site}))}/>
                <ChipFilter label="Status" options={STATUS_OPTIONS} selected={filters.status ?? []} onChange={(status) => setFilters((current) => ({...current, status}))}/>
                <ChipFilter label="Streams from" options={STREAMS_FROM_OPTIONS} selected={filters.streamsFrom ?? []} onChange={(streamsFrom) => setFilters((current) => ({...current, streamsFrom}))}/>
                <ChipFilter label="Format" options={FORMAT_OPTIONS} selected={filters.format ?? []} onChange={(format) => setFilters((current) => ({...current, format}))}/>
            </ProfileTableFilters>

            <div className="form-row">
                <DataTable<StreamProfileReadView>
                    ariaLabel="Existing stream profiles"
                    columns={columns}
                    data={table.isLoading ? undefined : table.items}
                    loading={table.isLoading}
                    error={table.error}
                    rowKey={(p) => p.id}
                    selection={tableSelection(selection)}
                    rowAriaLabel={(p) => `${p.type} ${p.streamProfileImpl.effectiveTitle}`}
                    mobileSummary={(p) => (
                        <>
                            <span className="mobile-summary-title">{p.streamProfileImpl.effectiveTitle}</span>
                            <span className="mobile-summary-meta">
                                <span>{acrossSites(p, (site) => site.preferredFormat, (format) => PreferredFormatReg.getLabelLoose(format))}</span>
                                <span aria-hidden="true">•</span>
                                <span>{STREAM_PROFILE_TYPES[p.type].label}</span>
                                <span className={`mobile-summary-status ${p.enableProfile ? 'is-success' : ''}`}>
                                    {p.enableProfile ? 'Enabled' : 'Disabled'}
                                </span>
                            </span>
                        </>
                    )}
                    rowHref={(p) => `/edit-stream-profile/${p.type}/${p.id}`}
                    actions={(p) => [
                        {
                            href: `/edit-stream-profile/${p.type}/${p.id}`,
                            icon: faIcon('fass', 'pen-to-square'),
                            text: 'Edit',
                            classes: 'btn',
                        },
                        {
                            onClick: () => confirmRef.current?.open(p),
                            icon: faIcon('fass', 'trash'),
                            text: 'Delete',
                            classes: 'btn btn-danger',
                        },
                    ]}
                />
                <LoadMore {...table} noun="profiles"/>
            </div>

            <ProfileBulkEdit
                selection={selection}
                endpoint="stream-profiles"
                noun={['stream profile', 'stream profiles']}
                names={names}
                fields={BULK_FIELDS}
                canEnable
                deleteNote="Their feed links stop working."
                invalidate={[['streamProfilesView']]}
            />

            <ConfirmDeleteDialog
                ref={confirmRef}
                title="Delete stream profile"
                subjectProp="effectiveTitle"
                deleteRequest={(p: StreamProfileReadView) => (
                    fetch(`${apiUrl()}/${STREAM_PROFILE_TYPES[p.type].endpoint}/${p.id}`, {method: 'DELETE', credentials: 'include'})
                )}
                invalidateQueries={[["streamProfilesView"]]}
                inUseMessage="This stream profile is in use, it cannot be deleted"
            />
        </section>
    )
}

/** What a profile covers, in a few words. */
function coverage(profile: StreamProfileReadView, siteName: (key: string) => string): string {
    if (profile.scope === 'collection') return profile.collectionTitle ?? '—'
    if (profile.scope === 'all') return 'Every collection'
    const count = `${profile.coveredCollections} ${profile.coveredCollections === 1 ? 'collection' : 'collections'}`
    return profile.scope === 'site' ? `Everything from ${siteName(profile.siteKey ?? '')} (${count})` : count
}
