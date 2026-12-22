import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {useEffect, useRef} from 'react'
import {useLocation} from 'react-router-dom'
import {faIcon} from '../../icons/faIcon'
import {useNewVersion} from '../../lib/puller'
import Notice from '../common/Notice'
import './NewVersionNotice.css'

/** Says that a newer VODLoft is ready, with a button to load it. The page is not loaded again by itself, so nothing you
 * are typing or looking at is lost; going to another page loads the new VODLoft there, as nothing on the old page is
 * kept by that move anyway. */
export default function NewVersionNotice() {
    const newer = useNewVersion()
    const location = useLocation()
    const path = useRef(location.pathname)

    useEffect(() => {
        if (location.pathname === path.current) return
        path.current = location.pathname
        if (newer) window.location.reload()
    }, [location.pathname, newer])

    if (!newer) return null

    return (
        <Notice
            icon={faIcon('fass', 'circle-up')}
            className="new-version-notice"
            action={(
                <button type="button" className="btn btn-primary" onClick={() => window.location.reload()}>
                    <FontAwesomeIcon icon={faIcon('fass', 'arrows-rotate')} aria-hidden="true"/> Reload
                </button>
            )}
        >
            A new version of VODLoft is ready.
        </Notice>
    )
}
