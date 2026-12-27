import {useRef, useState, type DragEvent, type ReactNode} from 'react'
import './FileDropZone.css'

/**
 * A dashed area that takes files dropped on it, around the buttons that choose them, with a line that says what to
 * drop. While a file is dragged over it, it lights up. Once it holds what it is for, `filled` shows what that is above
 * the buttons, in a solid green area that still takes a new file.
 */
export default function FileDropZone({hint, filled, disabled = false, onFiles, className, children}: {
    hint: ReactNode
    filled?: ReactNode
    disabled?: boolean
    onFiles: (files: File[]) => void
    className?: string
    children?: ReactNode
}) {
    const [dragging, setDragging] = useState(false)
    // Dragging over a button inside the zone leaves the zone itself; count enters and leaves so it stays lit.
    const depth = useRef(0)

    const carriesFiles = (event: DragEvent) => Array.from(event.dataTransfer.types).includes('Files')

    const onDragEnter = (event: DragEvent) => {
        if (!carriesFiles(event)) return
        event.preventDefault()
        depth.current += 1
        if (!disabled) setDragging(true)
    }
    const onDragOver = (event: DragEvent) => {
        if (!carriesFiles(event)) return
        event.preventDefault()
        event.dataTransfer.dropEffect = disabled ? 'none' : 'copy'
    }
    const onDragLeave = () => {
        depth.current = Math.max(0, depth.current - 1)
        if (!depth.current) setDragging(false)
    }
    const onDrop = (event: DragEvent) => {
        if (!carriesFiles(event)) return
        event.preventDefault()
        depth.current = 0
        setDragging(false)
        const files = Array.from(event.dataTransfer.files)
        if (!disabled && files.length) onFiles(files)
    }

    return (
        <div
            className={['file-drop', filled && 'is-filled', dragging && 'is-dragging', className].filter(Boolean).join(' ')}
            onDragEnter={onDragEnter}
            onDragOver={onDragOver}
            onDragLeave={onDragLeave}
            onDrop={onDrop}
        >
            {filled && <div className="file-drop__filled">{filled}</div>}
            {children && <div className="file-drop__actions">{children}</div>}
            <small className="file-drop__hint">{hint}</small>
        </div>
    )
}
