import type {IconProp} from '@fortawesome/fontawesome-svg-core'
import type {ReactNode} from 'react'
import Notice from '../common/Notice'
import './PageBanner.css'

export type PageBannerTone = 'info' | 'warning'

/**
 * A message at the top of every page, such as that a newer VODLoft is ready. Every such message uses this banner, so
 * they all look the same; ``tone`` says whether it is news (``info``) or something to keep in mind (``warning``).
 * Show one by adding its component to ``PageBanners``.
 */
export default function PageBanner({icon, tone = 'info', action, children}: {
    icon: IconProp
    tone?: PageBannerTone
    action?: ReactNode
    children: ReactNode
}) {
    return (
        <Notice icon={icon} action={action} className={`page-banner page-banner-${tone}`}>
            {children}
        </Notice>
    )
}
