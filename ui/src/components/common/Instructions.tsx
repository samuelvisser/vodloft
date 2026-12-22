import {useState, type ReactNode} from 'react'
import ReadOnlyOutputTemplateCode from '../LocalMediaProfile/ReadOnlyOutputTemplateCode'
import CodeBox from './CodeBox'
import './Instructions.css'

export type InstructionStep = {
    text: ReactNode
    /** A command to run for this step, shown in a box with a copy button. Give it so that it works as it is. */
    command?: string
    /** Jinja code of an output path template, shown formatted and in color, in a box with a copy button. */
    template?: string
    /** What VODLoft itself does for this step, as a button in it. */
    action?: {label: string, className?: string, run: () => unknown, description?: string}
    /** Buttons beside the step that open the pages it is about. */
    links?: {label: string, url: string}[]
}

function ActionButton({label, className = 'btn btn-secondary', run, description}: NonNullable<InstructionStep['action']>) {
    const [busy, setBusy] = useState(false)
    return (
        <button
            type="button" className={`${className} instructions-action`} disabled={busy}
            onClick={() => { setBusy(true); void Promise.resolve(run()).finally(() => setBusy(false)) }}
            aria-label={description}
        >
            {label}
        </button>
    )
}

/** Steps the user can follow outside VODLoft, such as exporting cookies, folded away until asked for. The page that
 *  shows them only says what the steps are; how they look is decided here, so they look the same everywhere. */
export default function Instructions({title, intro, steps, note}: {
    /** What the user opens the steps with, such as "How do I get cookies?". */
    title: ReactNode
    /** What the steps are for, when the title and the text around them do not say. */
    intro?: ReactNode
    steps: InstructionStep[]
    /** What to know besides the steps, shown under them. */
    note?: ReactNode
}) {
    return (
        <details className="instructions">
            <summary>{title}</summary>
            {intro && <p>{intro}</p>}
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
                        {step.command && <CodeBox source={step.command} what="command"><code>{step.command}</code></CodeBox>}
                        {step.template && (
                            <CodeBox source={step.template} what="code">
                                <ReadOnlyOutputTemplateCode source={step.template} label="Output path template code"/>
                            </CodeBox>
                        )}
                    </li>
                ))}
            </ol>
            {note && <p>{note}</p>}
        </details>
    )
}
