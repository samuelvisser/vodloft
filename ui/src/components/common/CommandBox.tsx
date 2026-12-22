import {useRef, useState} from 'react'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {faIcon} from '../../icons/faIcon'

/** Copies what ``element`` shows. Browsers only offer their clipboard over https, and many reach VODLoft over http:
 *  there it selects the text and copies the selection, which also leaves it selected if that is refused. */
async function copyFrom(element: HTMLElement): Promise<boolean> {
    try {
        await navigator.clipboard.writeText(element.textContent ?? '')
        return true
    } catch {
        window.getSelection()?.selectAllChildren(element)
        return document.execCommand('copy')
    }
}

/** A command to paste into a terminal, with a button that copies it. */
export default function CommandBox({command}: {command: string}) {
    const code = useRef<HTMLElement>(null)
    const [copied, setCopied] = useState(false)

    const copy = async () => {
        if (!code.current || !await copyFrom(code.current)) return
        setCopied(true)
        setTimeout(() => setCopied(false), 2000)
    }

    return (
        <div className="command-box">
            <code ref={code}>{command}</code>
            <button
                type="button"
                className="command-box-copy"
                onClick={() => void copy()}
                aria-label={copied ? 'Command copied' : 'Copy command'}
                title={copied ? 'Copied!' : 'Copy command'}
                aria-live="polite"
            >
                <FontAwesomeIcon icon={faIcon('fass', copied ? 'check' : 'copy')} aria-hidden="true"/>
            </button>
        </div>
    )
}
