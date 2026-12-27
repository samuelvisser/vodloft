import type {ReactNode} from 'react'
import {useEffect, useId, useRef, useState} from 'react'
import type {IconProp} from '@fortawesome/fontawesome-svg-core'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {faIcon} from '../../icons/faIcon'
import Modal from '../Modal/Modal'

import './ConfirmDialog.css'

export type ConfirmDialogButton = {
    label: ReactNode
    onClick: () => void | Promise<void>
    icon?: IconProp
    iconSpin?: boolean
    className?: string
    disabled?: boolean
}

export type ConfirmDialogCancelButton = Omit<Partial<ConfirmDialogButton>, 'label'> & {
    label?: ReactNode
}

type ConfirmDialogProps = {
    open: boolean
    title: ReactNode
    children: ReactNode
    onDismiss: () => void
    icon?: IconProp
    iconTone?: 'default' | 'danger'
    confirmButton: ConfirmDialogButton
    secondaryButton?: ConfirmDialogButton
    showCancelButton?: boolean
    cancelButton?: ConfirmDialogCancelButton
    dismissOnOverlayClick?: boolean
    /** Escape cancels, so turn it off while that would throw away what the person filled in. */
    dismissOnEscape?: boolean
    /** Off for a dialog that must grow past the screen instead of scrolling its content; see ``Modal``. */
    scrollable?: boolean
    className?: string
}

export default function ConfirmDialog({
    open,
    title,
    children,
    onDismiss,
    icon,
    iconTone = 'default',
    confirmButton,
    secondaryButton,
    showCancelButton = true,
    cancelButton,
    dismissOnOverlayClick = true,
    dismissOnEscape = true,
    scrollable = true,
    className,
}: ConfirmDialogProps) {
    const autoId = useId()
    const titleId = `confirm-dialog-title-${autoId}`
    const descriptionId = `confirm-dialog-description-${autoId}`

    // While a button's async onClick is still running, every button is disabled and the
    // pressed one shows a spinner, so a slow request can't be started twice.
    const [pending, setPending] = useState<'confirm' | 'secondary' | 'cancel' | null>(null)
    const pendingRef = useRef(false)
    const mountedRef = useRef(true)
    useEffect(() => () => {
        mountedRef.current = false
    }, [])

    if (!open) return null

    const run = (which: 'confirm' | 'secondary' | 'cancel', onClick: () => void | Promise<void>) => {
        if (pendingRef.current) return
        const result = onClick()
        if (!(result instanceof Promise)) return
        pendingRef.current = true
        setPending(which)
        result
            // The button's own handler tells the person what went wrong; a failure it let through is still not
            // left as an unhandled rejection.
            .catch((exc: unknown) => console.error('A confirm dialog action failed', exc))
            .finally(() => {
                pendingRef.current = false
                if (mountedRef.current) setPending(null)
            })
    }

    const busy = pending !== null
    const dismiss = () => {
        if (!busy) onDismiss()
    }
    const onCancel = cancelButton?.onClick ?? onDismiss
    const spinnerIcon = faIcon('fass', 'spinner')

    return (
        <Modal
            onDismiss={dismiss}
            dismissOnOverlayClick={dismissOnOverlayClick}
            dismissOnEscape={dismissOnEscape}
            scrollable={scrollable}
            className={['modal', className].filter(Boolean).join(' ')}
            labelledBy={titleId}
            describedBy={descriptionId}
        >
            <div className="modal-header">
                {icon && (
                    <div className={`modal-icon${iconTone === 'danger' ? ' danger' : ''}`} aria-hidden>
                        <FontAwesomeIcon icon={icon}/>
                    </div>
                )}
                <h2 id={titleId} className="modal-title">{title}</h2>
            </div>

            <div id={descriptionId} className="confirm-dialog-content modal-body">
                {children}
            </div>

            <div className="modal-actions">
                {showCancelButton && (
                    <button
                        type="button"
                        className={cancelButton?.className ?? 'btn'}
                        disabled={cancelButton?.disabled || busy}
                        onClick={() => run('cancel', onCancel)}
                    >
                        {pending === 'cancel' ? (
                            <FontAwesomeIcon icon={spinnerIcon} spin aria-hidden="true"/>
                        ) : cancelButton?.icon && (
                            <FontAwesomeIcon
                                icon={cancelButton.icon}
                                spin={cancelButton.iconSpin}
                                aria-hidden="true"
                            />
                        )}
                        {cancelButton?.label ?? 'Cancel'}
                    </button>
                )}
                {secondaryButton && (
                    <button
                        type="button"
                        className={secondaryButton.className ?? 'btn'}
                        disabled={secondaryButton.disabled || busy}
                        onClick={() => run('secondary', secondaryButton.onClick)}
                    >
                        {pending === 'secondary' ? (
                            <FontAwesomeIcon icon={spinnerIcon} spin aria-hidden="true"/>
                        ) : secondaryButton.icon && (
                            <FontAwesomeIcon
                                icon={secondaryButton.icon}
                                spin={secondaryButton.iconSpin}
                                aria-hidden="true"
                            />
                        )}
                        {secondaryButton.label}
                    </button>
                )}
                <button
                    type="button"
                    className={confirmButton.className ?? 'btn btn-primary'}
                    disabled={confirmButton.disabled || busy}
                    aria-busy={pending === 'confirm' || undefined}
                    onClick={() => run('confirm', confirmButton.onClick)}
                >
                    {pending === 'confirm' ? (
                        <FontAwesomeIcon icon={spinnerIcon} spin aria-hidden="true"/>
                    ) : confirmButton.icon && (
                        <FontAwesomeIcon
                            icon={confirmButton.icon}
                            spin={confirmButton.iconSpin}
                            aria-hidden="true"
                        />
                    )}
                    {confirmButton.label}
                </button>
            </div>
        </Modal>
    )
}
