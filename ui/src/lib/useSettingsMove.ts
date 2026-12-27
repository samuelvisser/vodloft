import {useRef, useState} from 'react'

import {ChangePreviewSchema, type ChangePreview} from '../types/schemas/change_preview'

/** A form whose save can move downloaded files, such as a new name that an output template names them by: before it
 * saves, it asks the server what the save moves, and shows the Move dialog when it moves anything. Saving from the
 * dialog sends the preview's fingerprint along, so the server refuses the save when it would now move something else.
 *
 * In the form's submit: ``if (!(await move.ready(url, body))) return``, then send ``move.fingerprint()`` with the
 * save. The dialog's Save calls ``move.agree()`` and submits the form again. */
export function useSettingsMove() {
    const [preview, setPreview] = useState<ChangePreview | null>(null)
    const agreed = useRef<string | null>(null)
    return {
        /** What the save moves, while the Move dialog shows it. */
        preview,
        /** Whether the save goes ahead now: not when it moves files, which the Move dialog shows first. A preview that
         * fails lets the save go ahead, which then says what is wrong. */
        async ready(url: string, body: unknown): Promise<boolean> {
            if (agreed.current !== null) return true
            const response = await fetch(url, {
                method: 'POST', credentials: 'include', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(body),
            }).catch(() => null)
            const found = response?.ok ? ChangePreviewSchema.parse(await response.json()) : null
            if (found && found.effects.renamed.length > 0) {
                setPreview(found)
                return false
            }
            return true
        },
        /** The user agreed to what the dialog shows: the next save goes ahead with it. */
        agree() {
            if (preview) agreed.current = preview.fingerprint
        },
        /** What to send with the save: the fingerprint of the preview the user agreed to, once. */
        fingerprint(): {fingerprint?: string} {
            const fingerprint = agreed.current
            agreed.current = null
            return fingerprint ? {fingerprint} : {}
        },
        close() {
            agreed.current = null
            setPreview(null)
        },
    }
}
