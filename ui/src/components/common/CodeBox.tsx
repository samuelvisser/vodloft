import {useRef, useState, type ReactNode} from 'react'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {faIcon} from '../../icons/faIcon'

/** Copies ``source``, which ``element`` shows. Browsers only offer their clipboard over https, and many reach VODLoft over http:
 *  there it selects the text and copies the selection, which also leaves it selected if that is refused. */
async function copyCode(source: string, element: HTMLElement): Promise<boolean> {
    try {
        await navigator.clipboard.writeText(source)
        return true
    } catch {
        window.getSelection()?.selectAllChildren(element)
        return document.execCommand('copy')
    }
}

/** Code to use somewhere else, such as a command for a terminal, with a button that copies ``source``. ``children``
 *  shows it, formatted for its language. */
export default function CodeBox({source, what, children}: {
    source: string
    /** What the button copies, such as "command". */
    what: string
    children: ReactNode
}) {
    const code = useRef<HTMLDivElement>(null)
    const [copied, setCopied] = useState(false)

    const copy = async () => {
        if (!code.current || !await copyCode(source, code.current)) return
        setCopied(true)
        setTimeout(() => setCopied(false), 2000)
    }

    return (
        <div className="code-box">
            <div ref={code}>{children}</div>
            <button
                type="button"
                className="code-box-copy"
                onClick={() => void copy()}
                aria-label={copied ? 'Copied' : `Copy ${what}`}
                title={copied ? 'Copied!' : `Copy ${what}`}
                aria-live="polite"
            >
                <FontAwesomeIcon icon={faIcon('fass', copied ? 'check' : 'copy')} aria-hidden="true"/>
            </button>
        </div>
    )
}
