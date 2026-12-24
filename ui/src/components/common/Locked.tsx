import {createContext, useContext, type ReactNode} from 'react'

import DisabledReason from './DisabledReason'
import './Locked.css'

/** Why every control inside an area can't be changed, such as a part of Settings the demo keeps as it is. */
const LockedReasonContext = createContext<string | undefined>(undefined)

/** Locks every ``Locked`` control inside it for ``reason``; without one, nothing is locked. */
export function LockedArea({reason, children}: {reason?: string, children: ReactNode}) {
    return <LockedReasonContext.Provider value={reason}>{children}</LockedReasonContext.Provider>
}

/** Why the area around it is locked, if it is. */
export function useLockedReason(): string | undefined {
    return useContext(LockedReasonContext)
}

type Props = {
    /** Why the controls inside can't be changed; left out, the reason of the ``LockedArea`` around it. */
    reason?: string
    placement?: 'side' | 'below' | 'below-start'
    as?: 'div' | 'span'
    className?: string
    children: ReactNode
}

/**
 * Shows the controls inside as they are, but unavailable, with the usual explanation of why: on hover or focus, and
 * on a tap or click on them. Without a reason it shows them as they are.
 */
export default function Locked({reason, placement = 'below-start', as = 'div', className, children}: Props) {
    const areaReason = useLockedReason()
    const why = reason ?? areaReason
    if (!why) return <>{children}</>
    const Host = as
    return (
        <DisabledReason reason={why} placement={placement} as={as} className={className}>
            {({describedBy, explain}) => (
                <Host className="vl-locked" onClick={explain} aria-describedby={describedBy}>
                    {/* A disabled fieldset turns off every form control inside; inert also keeps focus out of the others,
                        such as a code editor. */}
                    <fieldset disabled inert className="vl-locked__controls">{children}</fieldset>
                </Host>
            )}
        </DisabledReason>
    )
}
