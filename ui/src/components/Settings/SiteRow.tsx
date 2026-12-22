import {useEffect, useRef, useState, type MouseEvent, type ReactNode} from 'react'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'

import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import {faIcon} from '../../icons/faIcon'
import {useRemoveSite} from '../../lib/queries'
import toast from '../../lib/toast'
import './SiteSettingsCard.css'

export type SiteBadgeTone = 'own' | 'on' | 'off' | 'problem'

/** A short state shown next to a Site's name, such as "Own schedule" or "Cookies file". */
export function SiteBadge({tone, children}: {tone: SiteBadgeTone; children: string}) {
    return <span className={`site-settings-badge site-settings-badge--${tone}`}>{children}</span>
}

/** The list the Sites of one settings card stack in. */
export function SiteRows({className, children}: {className?: string; children: ReactNode}) {
    return <div className={['site-settings-sites', className].filter(Boolean).join(' ')}>{children}</div>
}

/** The trash button of an opened Site that has nothing in VODLoft. It sits in the row's header, which opens and
 *  closes the row on a click, so it only asks; the row shows the question beside itself. */
function RemoveSiteButton({name, onAsk}: {name: string; onAsk: () => void}) {
    const ask = (event: MouseEvent) => {
        event.preventDefault()
        event.stopPropagation()
        onAsk()
    }
    return (
        <button
            type="button" className="btn btn-secondary site-settings-site__remove" aria-label={`Remove ${name}`}
            title={`Remove ${name}`} onClick={ask}
        >
            <FontAwesomeIcon icon={faIcon('fass', 'trash')} aria-hidden="true"/>
        </button>
    )
}

/** Asks whether to remove a Site, and removes it. */
function RemoveSiteDialog({siteKey, name, onDone}: {siteKey: string; name: string; onDone: () => void}) {
    const removeSite = useRemoveSite()
    const remove = async () => {
        try {
            await removeSite(siteKey)
            toast.success(`${name} removed`)
            onDone()
        } catch (error) {
            toast.error((error as Error).message)
        }
    }
    return (
        <ConfirmDialog
            open
            title={`Remove ${name}?`}
            icon={faIcon('fass', 'trash')}
            iconTone="danger"
            onDismiss={onDone}
            confirmButton={{label: 'Remove', className: 'btn btn-danger', onClick: remove}}
        >
            <p>
                VODLoft has nothing from {name}, so it leaves every list of sites, with its cookies file.
                Add it again, or add something from it, to bring it back with everything VODLoft offers
                there and the settings it had.
            </p>
        </ConfirmDialog>
    )
}

/** One Site in a card of per-Site settings: its name, domains and badges, opened to show its body.
 *  ``forceOpen`` keeps it open, such as while one of its settings shows an error. The ``alone`` Site of a card
 *  that lists only one is always open, with nothing to fold. An opened ``removable`` Site, one with nothing in
 *  VODLoft, has a trash button in its header. A ``wanted`` Site, such as the one a link to its settings names, starts
 *  open and is scrolled to. */
export default function SiteRow({siteKey, name, domains, badges, removable = false, forceOpen = false, alone = false, wanted = false, bodyClassName, children}: {
    siteKey: string
    name: string
    domains: readonly string[]
    badges: ReactNode
    removable?: boolean
    forceOpen?: boolean
    alone?: boolean
    wanted?: boolean
    bodyClassName?: string
    children: ReactNode
}) {
    const [open, setOpen] = useState(wanted)
    // Outside the row: a click in a dialog inside its header would open or close the row.
    const [removing, setRemoving] = useState(false)
    const shown = open || forceOpen || alone
    const row = useRef<HTMLDetailsElement>(null)
    useEffect(() => {
        if (wanted) row.current?.scrollIntoView({block: 'start', behavior: 'smooth'})
    }, [wanted])
    return (
        <>
        <details
            ref={row}
            className={[
                'site-settings-site', shown && removable ? 'site-settings-site--removable' : null,
                alone ? 'site-settings-site--alone' : null,
            ].filter(Boolean).join(' ')}
            open={shown} onToggle={(event) => setOpen(event.currentTarget.open)}>
            <summary onClick={alone ? (event) => event.preventDefault() : undefined}>
                <span className="site-settings-site__name">
                    <strong>{name}</strong>
                    {domains.length ? <span>{domains.join(', ')}</span> : null}
                </span>
                <span className="site-settings-site__badges">{badges}</span>
                {shown && removable ? <RemoveSiteButton name={name} onAsk={() => setRemoving(true)}/> : null}
            </summary>
            <div className={['site-settings-site__body', bodyClassName].filter(Boolean).join(' ')}>{children}</div>
        </details>
        {removing ? <RemoveSiteDialog siteKey={siteKey} name={name} onDone={() => setRemoving(false)}/> : null}
        </>
    )
}
