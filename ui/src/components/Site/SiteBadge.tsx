import {useLibrarySites} from '../../lib/queries'

type SiteBadgeProps = {
    site?: {key: string, name: string} | null
    className?: string
}

/** A small label naming the Site a Library card's media is on. While the Library has media from one Site only, it
 *  says nothing, as the Library's Site filter does. */
export default function SiteBadge({site, className = ''}: SiteBadgeProps) {
    const sites = useLibrarySites()
    if (!site || sites.length < 2) return null
    return (
        <span className={`source-badge ${className}`.trim()} data-site={site.key}>
            {site.name}
        </span>
    )
}
