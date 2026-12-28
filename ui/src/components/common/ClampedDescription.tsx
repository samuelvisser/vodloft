import {useLayoutEffect, useRef, useState, type CSSProperties} from 'react'
import LinkedText from './LinkedText'
import './ClampedDescription.css'

type ClampedDescriptionProps = {
    text: string
    /** How many lines show until the user asks for more: three in a creator's header, ten under an episode. */
    lines: number
    className?: string
}

/** How tall one line of the element is, also when its line-height is "normal". */
function lineHeightOf(element: HTMLElement) {
    const value = parseFloat(getComputedStyle(element).lineHeight)
    if (!Number.isNaN(value)) return value
    const probe = document.createElement('span')
    probe.textContent = '\u200b'
    probe.style.display = 'block'
    element.appendChild(probe)
    const height = probe.getBoundingClientRect().height
    probe.remove()
    return height
}

/** The lines of the element (counted from 0) that hold text; an empty line of the description holds none. */
function linesWithText(element: HTMLElement) {
    const lineHeight = lineHeightOf(element)
    const top = element.getBoundingClientRect().top + parseFloat(getComputedStyle(element).paddingTop || '0')
    const range = document.createRange()
    range.selectNodeContents(element)
    const lines = new Set<number>()
    for (const rect of range.getClientRects()) {
        if (rect.width > 0) lines.add(Math.floor((rect.top + rect.height / 2 - top) / lineHeight))
    }
    return lines
}

/**
 * A description cut at a number of lines by CSS, which also draws the "…", with Read more under it when there is more.
 * When the lines shown would end on empty lines, it shows fewer, so the "…" follows the last line with text. Open, Show
 * less follows the text.
 */
export default function ClampedDescription({text, lines, className}: ClampedDescriptionProps) {
    const ref = useRef<HTMLParagraphElement>(null)
    const [open, setOpen] = useState(false)
    const [shown, setShown] = useState(lines)
    const [cut, setCut] = useState(false)
    const trimmed = text.trimEnd()
    useLayoutEffect(() => {
        const element = ref.current
        if (!element || open) return
        // Measured while cut, and again whenever the box changes size, such as when a font loads.
        const measure = () => {
            const filled = [...linesWithText(element)]
            const last = Math.max(-1, ...filled.filter((line) => line < lines))
            const count = last >= 0 ? last + 1 : lines
            setShown(count)
            setCut(filled.some((line) => line >= count))
        }
        measure()
        const observer = new ResizeObserver(measure)
        observer.observe(element)
        return () => observer.disconnect()
    }, [trimmed, open, lines])
    return (
        <div className={['clamped-description', className].filter(Boolean).join(' ')}>
            <p ref={ref} className={`clamped-description-text${open ? ' is-open' : ''}`} style={{'--clamp-lines': shown} as CSSProperties}>
                <LinkedText text={trimmed}/>
            </p>
            {(cut || open) && (
                <button type="button" className="read-more-toggle clamped-description-toggle" onClick={() => setOpen(!open)} aria-expanded={open}>
                    {open ? 'Show less' : 'Read more'}
                </button>
            )}
        </div>
    )
}
