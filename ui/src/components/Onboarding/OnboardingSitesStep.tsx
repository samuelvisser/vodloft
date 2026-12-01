import {useEffect, useId, useState} from 'react'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {useQueryClient} from '@tanstack/react-query'

import {faIcon} from '../../icons/faIcon'
import {apiUrl} from '../../lib/api'
import {useSiteChoices} from '../../lib/queries'
import type {SiteChoiceRead} from '../../types/schemas/source'
import {getErrorMessageFromResponse} from '../../utils/helpers'
import SiteIcon from '../common/SiteIcon'
import AddSiteByLink from '../Settings/AddSiteByLink'

/** What the user picked on this step, kept by the flow so going back shows it again. ``others`` are the Sites
 *  they added by address here, which stay in the grid even when unpicked. */
export type SitePicks = {picked: string[]; others: string[]}

type Props = {
    picks: SitePicks | null
    onPicks: (picks: SitePicks) => void
    onBack: () => void
    onContinue: () => void
}

/** yt-dlp's list of the sites it supports. */
const YTDLP_SITES = 'https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md'

/** Every list that shows the Sites VODLoft knows, which picking them changes. */
const SITE_QUERIES = [
    'siteChoices', 'siteAuthentication', 'sitesSettings', 'sourceSites', 'localMediaProfileSites',
    'localMediaProfilesView', 'sources',
    // An importer for a program made for one Site, such as WireLoft, is offered only while that Site is added.
    'importers',
] as const

function SiteTile({site, picked, onToggle}: {site: SiteChoiceRead; picked: boolean; onToggle: () => void}) {
    return (
        <button
            type="button" className={`onboarding-site${picked ? ' is-picked' : ''}`} aria-pressed={picked}
            onClick={onToggle}
        >
            <span className="onboarding-site__icon"><SiteIcon site={site}/></span>
            <span className="onboarding-site__copy">
                <strong>{site.name}</strong>
                {site.pitch ? <small>{site.pitch}</small> : null}
            </span>
            <span className="onboarding-site__tick" aria-hidden="true">
                <FontAwesomeIcon icon={faIcon('fass', 'check')}/>
            </span>
        </button>
    )
}

/** Onboarding's Sites step: the user picks the Sites they use from the popular ones, or from every Site VODLoft has
 *  a contract for under "Show more sites", or adds any other by its address. At least one is needed to continue. Continuing makes the picked Sites the ones VODLoft knows. */
export default function OnboardingSitesStep({picks, onPicks, onBack, onContinue}: Props) {
    const queryClient = useQueryClient()
    const {data: choices, error: loadError} = useSiteChoices()
    const [saving, setSaving] = useState(false)
    const listId = useId()
    const [error, setError] = useState<string | null>(null)

    // Only the Site VODLoft picks first starts picked, whatever an older VODLoft added before.
    useEffect(() => {
        if (choices && picks === null) onPicks({picked: choices.filter((site) => site.picked).map((site) => site.key), others: []})
    }, [choices, picks, onPicks])

    // Until the flow keeps the picks, show the first ones straight away instead of a moment without.
    const chosen = new Set(picks?.picked ?? (choices ?? []).filter((site) => site.picked).map((site) => site.key))
    const others = picks?.others ?? []
    const [showAll, setShowAll] = useState(false)
    // At first the popular Sites, with any other the user picked or added here. Shown all, every Site VODLoft
    // has a contract for, from A to Z.
    const shown = showAll
        ? (choices ?? []).filter((site) => site.listed || others.includes(site.key))
            .sort((a, b) => a.name.localeCompare(b.name, undefined, {sensitivity: 'base'}))
        : (choices ?? []).filter((site) => site.suggested || others.includes(site.key) || chosen.has(site.key))
    const toggle = (key: string) => {
        const next = new Set(chosen)
        if (next.has(key)) next.delete(key)
        else next.add(key)
        onPicks({picked: [...next], others})
    }
    const pickedNames = (choices ?? []).filter((site) => chosen.has(site.key)).map((site) => site.name)

    const save = async () => {
        setSaving(true)
        setError(null)
        try {
            const response = await fetch(`${apiUrl()}/sources/site-choices`, {
                method: 'PUT',
                credentials: 'include',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({keys: [...chosen]}),
            })
            if (!response.ok) {
                const {error: message} = await getErrorMessageFromResponse(response)
                setError(message || 'VODLoft could not save the sites. Please try again.')
                return
            }
            await Promise.all(SITE_QUERIES.map((key) => queryClient.invalidateQueries({queryKey: [key]})))
            onContinue()
        } catch {
            setError('VODLoft could not save the sites. Check the connection and try again.')
        } finally {
            setSaving(false)
        }
    }

    return (
        <>
            <div className="onboarding-section-heading">
                <span className="onboarding-eyebrow">Sites</span>
                <h1>Which sites will you use?</h1>
                <p>
                    VODLoft downloads from YouTube and over a thousand other sites. Pick the ones you use. You can add
                    more at any time, and a site is also added when you paste a link from it.
                </p>
            </div>
            {loadError && <div className="form-error-card" role="alert">Could not load the sites: {loadError.message}</div>}
            {choices && (
                <>
                    <div id={listId} className="onboarding-sites" role="group" aria-label="Sites you use">
                        {shown.map((site) => (
                            <SiteTile key={site.key} site={site} picked={chosen.has(site.key)} onToggle={() => toggle(site.key)}/>
                        ))}
                    </div>
                    {showAll && (
                        <p className="onboarding-sites-more-note">
                            <FontAwesomeIcon icon={faIcon('fass', 'circle-info')}/>
                            <span>
                                VODLoft supports many more sites
                                through <a href={YTDLP_SITES} target="_blank" rel="noreferrer">yt-dlp</a>, and still
                                tries to download from a site without support of its own. Add its link below if you
                                don't see the site you want.
                            </span>
                        </p>
                    )}
                    <div className="onboarding-sites-toggle">
                        <button
                            className="btn btn-small" type="button" aria-expanded={showAll} aria-controls={listId}
                            onClick={() => setShowAll(!showAll)}
                        >
                            {showAll ? 'Show less' : 'Show more sites'}
                            <FontAwesomeIcon icon={faIcon('fass', showAll ? 'chevron-up' : 'chevron-down')} aria-hidden="true"/>
                        </button>
                    </div>
                </>
            )}
            <div className="onboarding-sites-other">
                <AddSiteByLink
                    help="Another site? Type its address, such as nebula.tv, or paste a link to a page on it."
                    onAdded={(site) => onPicks({
                        picked: [...new Set([...chosen, site.key])],
                        others: others.includes(site.key) ? others : [...others, site.key],
                    })}
                />
            </div>
            {error && <div className="form-error-card" role="alert">{error}</div>}
            <div className="onboarding-stage-actions">
                <button className="btn" type="button" onClick={onBack}>Back</button>
                <span className={`onboarding-sites-count${chosen.size ? '' : ' is-needed'}`} role="status">
                    {chosen.size
                        ? `${chosen.size} ${chosen.size === 1 ? 'site' : 'sites'}: ${pickedNames.join(', ')}`
                        : <><FontAwesomeIcon icon={faIcon('fass', 'circle-info')}/> Pick at least one site to continue</>}
                </span>
                <button className="btn btn-primary" type="button" onClick={() => void save()} disabled={!chosen.size || saving}>
                    {saving ? 'Saving…' : 'Continue'}
                    <FontAwesomeIcon icon={faIcon('fass', 'arrow-right')}/>
                </button>
            </div>
        </>
    )
}
