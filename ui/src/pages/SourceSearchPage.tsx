import {useEffect, useState} from 'react'
import {canUseSite} from '../lib/access'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {Link, useNavigate, useParams, useSearchParams} from 'react-router-dom'
import {faIcon} from '../icons/faIcon'
import {ClearInputButton} from '../components/common/ClearInputButton'

import {toImageUrl} from '../components/Episode/EpisodeCard'
import {useCollections, useSourceLookup, useSourceSearch} from '../lib/queries'
import {SearchNoticeRead, SearchResultRead, SourceFeature, kindNames, sourceHas} from '../types/schemas/source'
import {capitalized} from '../types/creator'
import {AccessBadge} from '../components/common/AccessLocked'
import {useDocumentTitle} from '../lib/useDocumentTitle'

/** How the search was answered, such as through an API or a slower fallback. */
function SearchNotice({notice}: {notice: SearchNoticeRead}) {
    return (
        <p className={`search-notice search-notice--${notice.tone}`} role="status">
            <span className="search-notice__badge">{notice.badge}</span>
            <span>
                {notice.text}
                {notice.linkLabel && notice.linkPath && <> <Link to={notice.linkPath}>{notice.linkLabel}</Link></>}
            </span>
        </p>
    )
}

type SourceSearchPageProps = {
    /** The Source to search, when it does not come from the page's address. */
    sourceId?: string
    /** Which of the Source's search Sites to search, when it does not come from the page's address. */
    siteKey?: string
    /** What choosing a result does, instead of opening the page that adds it. */
    onChoose?: (result: SearchResultRead) => void
}

/** Browse a Site whose Source has no catalogue by searching it. */
export default function SourceSearchPage({sourceId: givenSourceId, siteKey: givenSiteKey, onChoose}: SourceSearchPageProps = {}) {
    const navigate = useNavigate()
    const routeParams = useParams()
    const sourceId = givenSourceId ?? routeParams.sourceId
    const [params, setParams] = useSearchParams()
    const siteKey = givenSiteKey ?? routeParams.siteKey
    const source = useSourceLookup().get(sourceId ?? '')
    const site = source?.searchSites.find((candidate) => candidate.key === siteKey)
    const canSearch = !!site && sourceHas(source, SourceFeature.SEARCH) && canUseSite(site.key)
    // Every Site's search has a Search button. A Site whose searches cost nothing also searches while the user types;
    // each search costs something on the others, so they search only when asked.
    const asYouType = !site?.costlySearch
    const [search, setSearch] = useState(params.get('q') ?? '')
    const [query, setQuery] = useState(search.trim())
    const submit = (value: string) => {
        setQuery(value)
        // Keep the search in the link, so going back returns to the same results.
        if ((params.get('q') ?? '') !== value) setParams(value ? {q: value} : {}, {replace: true})
    }
    useEffect(() => {
        if (!asYouType) return
        const timer = window.setTimeout(() => submit(search.trim()), 400)
        return () => window.clearTimeout(timer)
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [search, asYouType])
    const results = useSourceSearch(canSearch ? sourceId : undefined, siteKey, query)
    const searching = !!query && results.isFetching
    const {data: localCollections} = useCollections()
    const sourceName = site?.name ?? siteKey ?? 'this service'
    useDocumentTitle(source && !canSearch ? 'Browse' : `Search ${sourceName}`)

    const choose = (result: SearchResultRead) => {
        if (onChoose) {
            onChoose(result)
            return
        }
        if (result.kind === 'collection') {
            const local = localCollections?.find((collection) => collection.sourceKey === sourceId && collection.slug === result.slug)
            if (local) navigate(`/collection/${local.slug}`)
            else navigate(`/add-collection?url=${encodeURIComponent(result.url)}`)
            return
        }
        navigate(`/add?url=${encodeURIComponent(result.url)}`)
    }

    if (source && !canSearch) {
        return (
            <section className="view browse-view" aria-labelledby="browse-title">
                <h1 id="browse-title">Browse</h1>
                <p>{sourceName} cannot be searched. Paste a link on the Add media page instead.</p>
                <Link className="btn btn-primary" to="/add">Add media</Link>
            </section>
        )
    }

    return (
        <section className="view browse-view" aria-labelledby="browse-title">
            <div className="view-header">
                <div>
                    <h1 id="browse-title">Search {sourceName}</h1>
                    <p className="view-description">Find a collection or video to add, view, or download.</p>
                </div>
            </div>
            <form className="browse-toolbar browse-toolbar--submit" role="search" onSubmit={(event) => {
                event.preventDefault()
                submit(search.trim())
            }}>
                <label className="browse-search has-clear-button">
                    <span className="sr-only">Search {sourceName}</span>
                    <FontAwesomeIcon icon={faIcon('fass', 'magnifying-glass')} aria-hidden="true"/>
                    <input type="search" enterKeyHint="search" autoFocus value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search by name"/>
                    {search && <ClearInputButton label="Clear the search" onClear={() => {
                        setSearch('')
                        submit('')
                    }}/>}
                </label>
                <button className="btn btn-primary browse-search__submit" type="submit" disabled={searching || !search.trim()}>
                    {searching ? 'Searching…' : 'Search'}
                </button>
            </form>

            {site?.searchNote && (
                <p className="search-notice search-notice--note" role="note">
                    <FontAwesomeIcon icon={faIcon('fass', 'circle-info')} aria-hidden="true"/>
                    <span>{site.searchNote}</span>
                </p>
            )}
            {query && results.data?.notice && <SearchNotice notice={results.data.notice}/>}

            {!query ? null : results.isPending ? <p>Searching {sourceName}…</p> : results.error ? (
                <div className="form-error-card" role="alert">{results.error.message}</div>
            ) : !results.data.results.length ? (
                <div className="catalog-empty">
                    <FontAwesomeIcon icon={faIcon('fass', 'magnifying-glass')}/>
                    <p>Nothing at {sourceName} matches your search.</p>
                </div>
            ) : (
                <div className="catalog-collection-grid" role="list" aria-label={`${sourceName} results`}>
                    {results.data.results.map((result) => {
                        const image = toImageUrl(result.imageUrl)
                        const added = result.kind === 'collection' && localCollections?.some((collection) => collection.sourceKey === sourceId && collection.slug === result.slug)
                        return (
                            <button className="collection-summary-card catalog-collection-card" type="button" role="listitem" key={`${result.kind}-${result.slug}`} onClick={() => choose(result)}>
                                <span className="collection-summary-art">
                                    {image ? <img src={image} alt="" loading="lazy" decoding="async"/> : <span className="collection-art-placeholder"><FontAwesomeIcon icon={faIcon('fass', 'tv')}/></span>}
                                </span>
                                <span className="collection-summary-copy">
                                    <strong className="collection-summary-title">{result.title}</strong>
                                    <span className="collection-summary-author">{[result.kindLabel ?? capitalized(kindNames(source, result.kind)?.singular ?? ''), result.authorName, ...(result.facts ?? [])].filter(Boolean).join(' · ')}</span>
                                    {result.description && <span className="collection-summary-description">{result.description}</span>}
                                    {result.access && <span><AccessBadge label={result.accessLabel}/></span>}
                                </span>
                                {added && <span className="catalog-added"><FontAwesomeIcon icon={faIcon('fass', 'check')}/> In library</span>}
                            </button>
                        )
                    })}
                </div>
            )}
        </section>
    )
}
