import {type KeyboardEvent as ReactKeyboardEvent, type RefObject, useCallback, useEffect, useRef} from 'react'

const FOCUSABLE = [
    'a[href]', 'button:not([disabled])', 'input:not([disabled]):not([type="hidden"])', 'select:not([disabled])',
    'textarea:not([disabled])', '[tabindex]:not([tabindex="-1"])', '[contenteditable="true"]',
].join(',')
const FIELDS = 'input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled])'

function focusable(dialog: HTMLElement): HTMLElement[] {
    return Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE))
        .filter(element => element.getClientRects().length > 0 && !element.closest('[inert]'))
}

/**
 * Keyboard focus for a modal dialog: it moves into the dialog when it opens (to its first field, or the dialog
 * itself, never straight onto a button that deletes something), Tab and Shift+Tab stay inside it, and focus goes
 * back to what had it when the dialog closes. Give the dialog `tabIndex={-1}` and the returned `onKeyDown`.
 */
export function useDialogFocus(dialog: RefObject<HTMLElement | null>, open = true) {
    const opener = useRef<Element | null>(null)

    useEffect(() => {
        if (!open) return
        opener.current = document.activeElement
        const element = dialog.current
        // A field with autoFocus already took it.
        if (element && !element.contains(document.activeElement)) {
            const field = element.querySelector<HTMLElement>(FIELDS)
            ;(field && field.getClientRects().length > 0 ? field : element).focus({preventScroll: true})
        }
        return () => {
            const previous = opener.current
            if (previous instanceof HTMLElement && previous.isConnected) previous.focus({preventScroll: true})
        }
    }, [dialog, open])

    return useCallback((event: ReactKeyboardEvent<HTMLElement>) => {
        const element = dialog.current
        if (event.key !== 'Tab' || !element) return
        const elements = focusable(element)
        if (elements.length === 0) {
            event.preventDefault()
            element.focus()
            return
        }
        const first = elements[0]
        const last = elements[elements.length - 1]
        const active = document.activeElement
        if (event.shiftKey && (active === first || active === element)) {
            event.preventDefault()
            last.focus()
        } else if (!event.shiftKey && active === last) {
            event.preventDefault()
            first.focus()
        }
    }, [dialog])
}

/**
 * Whether a click on a dialog's dimmed area started there too. A press that starts in the dialog and ends beside it,
 * such as selecting text or dragging, also clicks the dimmed area, and must not close the dialog.
 */
export function useOverlayClick(onClick: () => void) {
    const pressedOnOverlay = useRef(false)
    return {
        onMouseDown: (event: {target: EventTarget, currentTarget: EventTarget}) => {
            pressedOnOverlay.current = event.target === event.currentTarget
        },
        onClick: (event: {target: EventTarget, currentTarget: EventTarget}) => {
            const started = pressedOnOverlay.current
            pressedOnOverlay.current = false
            if (started && event.target === event.currentTarget) onClick()
        },
    }
}
