import {useLayoutEffect, useRef, useState, type CSSProperties} from 'react'
import LinkedText from './LinkedText'
import './ClampedDescription.css'

type ClampedDescriptionProps = {
    text: string
    /** How many lines show until the user asks for more: two in a creator's header, ten under an episode. */
    lines: number
    className?: string
}

/**
 * A description cut at a number of lines, with Read more at the end of the last one when there is more, as on YouTube.
 * The text is cut by its height alone, so the only "…" is the one before Read more. Open, Show less follows the text.
 */
export default function ClampedDescription({text, lines, className}: ClampedDescriptionProps) {
    const ref = useRef<HTMLParagraphElement>(null)
    const [open, setOpen] = useState(false)
    const [cut, setCut] = useState(false)
    useLayoutEffect(() => {
        const element = ref.current
        if (!element || open) return
        // Measured while cut, and again whenever the box changes width.
        const measure = () => setCut(element.scrollHeight > element.clientHeight + 1)
        measure()
        const observer = new ResizeObserver(measure)
        observer.observe(element)
        return () => observer.disconnect()
    }, [text, open, lines])
    return (
        <div className={['clamped-description', cut && !open ? 'is-cut' : '', className].filter(Boolean).join(' ')}>
            <p ref={ref} className={`clamped-description-text${open ? ' is-open' : ''}`} style={{'--clamp-lines': lines} as CSSProperties}>
                <LinkedText text={text}/>
            </p>
            {(cut || open) && (
                <button type="button" className="clamped-description-toggle" onClick={() => setOpen(!open)} aria-expanded={open}>
                    {!open && <span aria-hidden="true">… </span>}
                    <span className="read-more-toggle">{open ? 'Show less' : 'Read more'}</span>
                </button>
            )}
        </div>
    )
}
