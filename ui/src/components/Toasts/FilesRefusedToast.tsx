import {useState, type ReactNode} from 'react'
import {useQueryClient} from '@tanstack/react-query'
import {deleteDownload, mayDeleteDownloads} from '../../lib/deleteDownload'
import {toast} from '../../lib/toast'
import type {FileAccess, Refusal} from '../../types/schemas/file_access'
import {FileAccessInstructions, RefusedError} from '../common/FileAccessInstructions'

/** What a finished action could not do for lack of permission, with the steps that help. */
export default function FilesRefusedToast({access, onClose, children}: {
    access: FileAccess
    onClose: () => void
    children: ReactNode
}) {
    const qc = useQueryClient()
    const [left, setLeft] = useState(access.deletes ?? [])
    const [refusal, setRefusal] = useState<Refusal | null>(null)

    const finishDelete = async () => {
        for (const [index, id] of left.entries()) {
            const refused = await deleteDownload(qc, id)
            if (refused) {
                setLeft(left.slice(index))
                setRefusal(refused)
                return
            }
        }
        onClose()
        toast.success(access.deletes?.length === 1 ? 'Download deleted' : 'Downloads deleted')
    }
    const onDelete = left.length > 0 && mayDeleteDownloads() ? finishDelete : undefined

    return (
        <span className="toast-with-action toast-with-action--stacked">
            {children}
            <FileAccessInstructions access={access} onDelete={onDelete}/>
            {refusal && <RefusedError error={refusal.error}/>}
            <span className="toast-with-action__buttons">
                <button type="button" className="btn" onClick={onClose}>Close</button>
            </span>
        </span>
    )
}
