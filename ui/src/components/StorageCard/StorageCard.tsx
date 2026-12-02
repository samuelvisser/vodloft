import {type PointerEvent as ReactPointerEvent, useCallback, useEffect, useId, useLayoutEffect, useRef, useState} from 'react'
import {createPortal} from 'react-dom'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {Link} from 'react-router-dom'
import './StorageCard.css'
import {faIcon} from '../../icons/faIcon'
import {useDiskForecasts} from '../../lib/queries'
import type {DiskForecastRead, DownloadDiskRead, LocalMediaProfilesStorageRead} from '../../types/schemas/local_media_profile'
import {formatBytes} from '../../utils/formatting'

const POPOVER_GAP = 6
const VIEWPORT_GUTTER = 8
const POPOVER_WIDTH = 300

const share = (part: number, disk: DownloadDiskRead) => disk.totalBytes ? `${(part / disk.totalBytes) * 100}%` : '0%'

/** The disk that fills up first: the one with the smallest share of free space. */
function fullestDisk(disks: DownloadDiskRead[]) {
    return disks.reduce<DownloadDiskRead | undefined>((fullest, disk) => (
        !fullest || disk.freeBytes / (disk.totalBytes || 1) < fullest.freeBytes / (fullest.totalBytes || 1) ? disk : fullest
    ), undefined)
}

function DiskBar({disk, level}: {disk: DownloadDiskRead, level: DiskForecastRead['level']}) {
    return <span className={`storage-disk-bar level-${level}`} aria-hidden="true">
        <i className="storage-vodloft" style={{width: share(disk.vodloftBytes, disk)}}/>
        <i className="storage-other" style={{width: share(disk.otherBytes, disk)}}/>
    </span>
}

/** "about 5 months", rounded to a unit that suits how far away it is. */
function fullIn(days: number) {
    if (days < 1) return 'less than a day'
    if (days < 14) return `about ${days} day${days === 1 ? '' : 's'}`
    if (days < 60) return `about ${Math.round(days / 7)} weeks`
    if (days < 730) return `about ${Math.round(days / 30.4)} months`
    return 'more than 2 years'
}

function DiskDetails({disk, forecast}: {disk: DownloadDiskRead, forecast?: DiskForecastRead}) {
    const level = forecast?.level ?? 'ok'
    return <div className="storage-disk">
        <div className="storage-disk-head">
            <strong>{disk.path}</strong>
            <span>{formatBytes(disk.totalBytes)}{disk.network ? ' · Network share' : ''}</span>
        </div>
        <DiskBar disk={disk} level={level}/>
        <ul className="storage-legend">
            <li><i className="storage-vodloft"/>VODLoft <b>{formatBytes(disk.vodloftBytes) || '0 KiB'}</b></li>
            <li><i className="storage-other"/>Other files <b>{formatBytes(disk.otherBytes) || '0 KiB'}</b></li>
            <li className={`level-${level}`}><i className="storage-free"/>Free <b>{formatBytes(disk.freeBytes) || '0 KiB'}</b></li>
        </ul>
        {!disk.writable && <p className="storage-disk-problem">
            <FontAwesomeIcon icon={faIcon('fass', 'triangle-exclamation')}/> Read-only: VODLoft can't save downloads here.
        </p>}
        {forecast?.daysUntilFull != null && <p className="storage-disk-forecast">
            Full in {fullIn(forecast.daysUntilFull)} at the rate new episodes added up here over the last month
        </p>}
        {disk.profileNames.length > 0 && <p className="storage-disk-profiles">Used by {disk.profileNames.join(', ')}</p>}
    </div>
}

/** The Home card with the Storage Used of every Local Media Profile and the room left on the disk that fills up first. */
export default function StorageCard({storage}: {storage?: LocalMediaProfilesStorageRead}) {
    const disks = storage?.disks ?? []
    const fullest = fullestDisk(disks)
    const readOnly = disks.some(disk => !disk.writable)
    const [open, setOpen] = useState(false)
    const [pinned, setPinned] = useState(false)
    const [position, setPosition] = useState({top: 0, left: 0})
    const id = useId()
    const triggerRef = useRef<HTMLButtonElement>(null)
    const popoverRef = useRef<HTMLDivElement>(null)
    // Asked once the card shows, so the estimate never holds up Home.
    const forecasts = useDiskForecasts(disks.length > 0).data ?? []
    // A disk only runs low when it is nearly full and will be full soon, which only its estimate tells.
    const forecastOf = (disk: DownloadDiskRead) => forecasts.find(forecast => forecast.path === disk.path)
    const fullestLevel = fullest ? forecastOf(fullest)?.level ?? 'ok' : undefined

    const close = useCallback(() => {
        setOpen(false)
        setPinned(false)
    }, [])

    const positionPopover = useCallback(() => {
        const trigger = triggerRef.current
        const popover = popoverRef.current
        if (!trigger || !popover) return
        const rect = trigger.getBoundingClientRect()
        const width = Math.min(POPOVER_WIDTH, window.innerWidth - VIEWPORT_GUTTER * 2)
        const left = Math.max(VIEWPORT_GUTTER, Math.min(rect.right - width, window.innerWidth - width - VIEWPORT_GUTTER))
        const below = rect.bottom + POPOVER_GAP
        const above = rect.top - popover.offsetHeight - POPOVER_GAP
        const top = below + popover.offsetHeight <= window.innerHeight - VIEWPORT_GUTTER || above < VIEWPORT_GUTTER ? below : above
        setPosition({top, left})
    }, [])

    useLayoutEffect(() => {
        if (open) positionPopover()
    }, [open, disks, positionPopover])

    useEffect(() => {
        if (!open) return
        const closeOnOutsidePointer = (event: PointerEvent) => {
            const target = event.target
            if (!(target instanceof Node)) return
            if (triggerRef.current?.contains(target) || popoverRef.current?.contains(target)) return
            close()
        }
        const closeOnEscape = (event: KeyboardEvent) => {
            if (event.key === 'Escape') close()
        }
        document.addEventListener('pointerdown', closeOnOutsidePointer)
        document.addEventListener('keydown', closeOnEscape)
        window.addEventListener('resize', positionPopover)
        window.addEventListener('scroll', positionPopover, true)
        return () => {
            document.removeEventListener('pointerdown', closeOnOutsidePointer)
            document.removeEventListener('keydown', closeOnEscape)
            window.removeEventListener('resize', positionPopover)
            window.removeEventListener('scroll', positionPopover, true)
        }
    }, [open, close, positionPopover])

    // A mouse opens the list while it rests on the chip; a click or a tap keeps it open until it is closed.
    const hover = (entering: boolean) => (event: ReactPointerEvent) => {
        if (event.pointerType !== 'mouse' || pinned) return
        setOpen(entering)
    }

    const popover = open && typeof document !== 'undefined'
        ? createPortal(
            <div
                id={id}
                ref={popoverRef}
                className="storage-popover"
                role="dialog"
                aria-label="Disks"
                style={{top: position.top, left: position.left}}
                onPointerEnter={hover(true)}
                onPointerLeave={hover(false)}
            >
                {disks.map(disk => <DiskDetails
                    key={disk.path}
                    disk={disk}
                    forecast={forecastOf(disk)}
                />)}
            </div>,
            document.body,
        )
        : null

    return <div className={`storage-card${fullestLevel ? ` level-${fullestLevel}` : ''}`}>
        <div className="storage-card-head">
            <Link to="/local-media-profiles">Storage used</Link>
            {fullest && <em>{formatBytes(fullest.freeBytes) || '0 KiB'} free</em>}
        </div>
        <div className="storage-card-value">
            <strong>{storage ? formatBytes(storage.storageSizeBytes) || '0 KiB' : '–'}</strong>
            {disks.length > 0 && <button
                ref={triggerRef}
                type="button"
                className={`storage-disks-chip${readOnly ? ' has-problem' : ''}`}
                title={readOnly ? 'A disk is read-only' : undefined}
                aria-expanded={open}
                aria-controls={id}
                onPointerEnter={hover(true)}
                onPointerLeave={hover(false)}
                onClick={() => {
                    if (pinned) close()
                    else {
                        setOpen(true)
                        setPinned(true)
                    }
                }}
            >
                {disks.length === 1 ? 'Disk info' : `${disks.length} disks`}
            </button>}
        </div>
        {fullest && fullestLevel && <DiskBar disk={fullest} level={fullestLevel}/>}
        {popover}
    </div>
}
