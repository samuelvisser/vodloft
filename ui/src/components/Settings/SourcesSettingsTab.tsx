import {useSiteAuthentication, useSources} from '../../lib/queries'
import {
    ANY_DOMAIN, SourceFeature, type SourceFeatureValue, SourceRead, sourceHas, sourceShown,
} from '../../types/schemas/source'
import SiteAuthenticationCard from '../Source/SiteAuthenticationCard'
import SourceSitesCard from '../Source/SourceSitesCard'
import SourceProgramCard from '../Source/SourceProgramCard'
import SourceSection from '../Source/SourceSection'
import SourceYtdlpOptionsCard from '../Source/SourceYtdlpOptionsCard'
import {sourceComponents} from '../Source/sourceComponents'
import type {SettingsTabProps} from './SettingsTabTypes'

// Features that are settings or details rather than kinds of content.
const SETTING_FEATURES = [
    SourceFeature.PROGRAM_UPDATES, SourceFeature.COOKIES, SourceFeature.OPTIONAL_COOKIES, SourceFeature.API_KEY,
    SourceFeature.SITE_API, SourceFeature.YTDLP_OPTIONS, SourceFeature.EPISODE_LOOKUPS, SourceFeature.COLLECTION_DETAILS,
    SourceFeature.PAGE_STREAMS, SourceFeature.OWN_STUDIO, SourceFeature.OWN_SEASONS,
] as const
type ShownFeature = Exclude<SourceFeatureValue, typeof SETTING_FEATURES[number]>

// Every feature that shows gets a label, so a new one can't show up under its raw name.
const FEATURE_LABELS: Record<ShownFeature, string> = {
    [SourceFeature.COLLECTIONS]: 'Collections',
    [SourceFeature.MOVIES]: 'Movies',
    [SourceFeature.MOVIE_EXTRAS]: 'Movie extras',
    [SourceFeature.BROWSE]: 'Browse',
    [SourceFeature.LOGIN]: 'Sign-in',
    [SourceFeature.ACCOUNT_SIGN_IN]: 'Account sign-in',
    [SourceFeature.LIVE_EPISODES]: 'Live episodes',
    [SourceFeature.PENDING_CHECKS]: 'Upcoming and live videos',
    [SourceFeature.MEMBERSHIP_LEVELS]: 'Membership levels',
    [SourceFeature.VIDEOS]: 'Single videos',
    [SourceFeature.EPISODE_LISTS]: 'Episode lists',
    [SourceFeature.LINK_COLLECTIONS]: 'Collections of your lists',
    [SourceFeature.CREATORS]: 'Creators',
    [SourceFeature.CHAPTERS]: 'Chapters',
    [SourceFeature.SEARCH]: 'Search',
    [SourceFeature.QUICK_CHECK]: 'Quick checks',
    [SourceFeature.CATALOGUE_REFRESH]: 'Daily refresh',
    [SourceFeature.METADATA_REFRESH]: 'Metadata refresh',
    [SourceFeature.FORMAT_CHOICES]: 'Quality choices',
}

/** What the Source supports, as labels in alphabetical order. */
function shownFeatureLabels(source: SourceRead): string[] {
    return source.features
        .filter((feature): feature is ShownFeature => feature in FEATURE_LABELS
            && !(SETTING_FEATURES as readonly string[]).includes(feature))
        .map((feature) => FEATURE_LABELS[feature])
        .sort((a, b) => a.localeCompare(b))
}

function SourceCard({source, tabProps}: {source: SourceRead; tabProps: SettingsTabProps}) {
    const {Settings, ApiKey} = sourceComponents(source.id)
    const {data: sites} = useSiteAuthentication(!!ApiKey)
    // A Source's settings for its API key, such as how to spend the YouTube API quota, only show while a Site that
    // takes the key is added.
    const settingsShown = Settings && (!ApiKey || !!sites?.some((site) => site.apiKeySourceKey === source.id))
    const parts = [
        sourceHas(source, SourceFeature.PROGRAM_UPDATES) ? <SourceProgramCard key="program" source={source}/> : null,
        settingsShown ? <Settings key="settings" {...tabProps}/> : null,
        sourceHas(source, SourceFeature.YTDLP_OPTIONS) ? <SourceYtdlpOptionsCard key="ytdlp-options" source={source}/> : null,
    ].filter(Boolean)
    // A Source with nothing to set is left out; what it supports shows on the Add media page.
    if (!parts.length) return null
    return (
        <SourceSection
            title={source.name}
            description={source.domains.includes(ANY_DOMAIN) ? 'Many sites' : source.domains.join(', ')}
            summaryExtra={
                <span className="source-feature-list" role="list" aria-label={`What ${source.name} supports`}>
                    {shownFeatureLabels(source).map((label) => (
                        <span key={label} className="source-badge" role="listitem">{label}</span>
                    ))}
                </span>
            }
        >
            {parts}
        </SourceSection>
    )
}

export default function SourcesSettingsTab(tabProps: SettingsTabProps) {
    const {data: sources, isLoading, error} = useSources()
    if (isLoading) return <p>Loading sources…</p>
    if (error) return <div className="form-error-card" role="alert">Could not load sources: {error.message}</div>
    return (
        <div className="source-card-list">
            <p className="view-description">
                The sites VODLoft can add media from. Signing in and API keys are optional, and set up per site under
                Authentication. Below that are the settings of each Source, the part of VODLoft that fetches from a site.
            </p>
            <SiteAuthenticationCard/>
            {(sources ?? []).filter(sourceShown).map((source) => (
                <SourceCard key={source.id} source={source} tabProps={tabProps}/>
            ))}
            <SourceSitesCard/>
        </div>
    )
}
