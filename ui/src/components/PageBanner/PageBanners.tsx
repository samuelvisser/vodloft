import BackgroundMigrationBanner from '../BackgroundMigrationBanner/BackgroundMigrationBanner'
import DemoBanner from '../DemoBanner/DemoBanner'
import NewVersionNotice from '../NewVersionNotice/NewVersionNotice'

/**
 * The messages shown at the top of every page, in this order. Each one is a component that shows a ``PageBanner`` when
 * it has something to say and nothing otherwise; a new page-wide message is one more line here.
 */
export default function PageBanners() {
    return (
        <>
            <NewVersionNotice/>
            <DemoBanner/>
            <BackgroundMigrationBanner/>
        </>
    )
}
