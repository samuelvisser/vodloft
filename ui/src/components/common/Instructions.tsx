import {useState, type ReactNode} from 'react'
import CommandBox from './CommandBox'
import './Instructions.css'

export type InstructionStep = {
    text: ReactNode
    /** A command to run for this step, shown in a box with a copy button. Give it so that it works as it is. */
    command?: string
    /** What VODLoft itself does for this step, as a button in it. */
    action?: {label: string, className?: string, run: () => Promise<unknown>}
    /** Buttons beside the step that open the pages it is about. */
    links?: {label: string, url: string}[]
}

function ActionButton({label, className = 'btn', run}: NonNullable<InstructionStep['action']>) {
    const [busy, setBusy] = useState(false)
    return (
        <button
            type="button" className={`${className} instructions-action`} disabled={busy}
            onClick={() => { setBusy(true); void run().finally(() => setBusy(false)) }}
        >
            {label}
        </button>
    )
}

/** Steps the user can follow outside VODLoft, such as exporting cookies, folded away until asked for. The page that
 *  shows them only says what the steps are; how they look is decided here, so they look the same everywhere. */
export default function Instructions({title, steps, note}: {
    /** What the user opens the steps with, such as "How do I get cookies?". */
    title: string
    steps: InstructionStep[]
    /** What to know besides the steps, shown under them. */
    note?: ReactNode
}) {
    return (
        <details className="instructions">
            <summary>{title}</summary>
            <ol>
                {steps.map((step, index) => (
                    <li key={index}>
                        <div className="instructions-step">
                            <span>{step.text}</span>
                            {step.links?.map((link) => (
                                <a key={link.url} className="btn" href={link.url} target="_blank" rel="noreferrer">{link.label}</a>
                            ))}
                        </div>
                        {step.action && <ActionButton {...step.action}/>}
                        {step.command && <CommandBox command={step.command}/>}
                    </li>
                ))}
            </ol>
            {note && <p>{note}</p>}
        </details>
    )
}
