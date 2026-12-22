import {useId, useState, type ReactNode} from 'react'
import ReadOnlyOutputTemplateCode from '../LocalMediaProfile/ReadOnlyOutputTemplateCode'
import CodeBox from './CodeBox'
import './Instructions.css'

type StepContent = {
    text: ReactNode
    /** A command to run for this step, shown in a box with a copy button. Give it so that it works as it is,
     *  with line breaks where they make it easier to read: a line never wraps. */
    command?: string
    /** Jinja code of an output path template, shown formatted and in color, in a box with a copy button. */
    template?: string
    /** What VODLoft itself does for this step, as a button in it. */
    action?: {label: string, className?: string, run: () => unknown, description?: string}
    /** Buttons beside the step that open the pages it is about. */
    links?: {label: string, url: string}[]
}

/** One of the ways to do a step. */
export type StepChoice = StepContent & {
    label: string
    /** When this is the way to take, in a few words. */
    when: string
}

export type InstructionStep = StepContent & {
    /** The ways to do this step when the user takes exactly one of them, the usual one first. Only the picked one
     *  opens, so nobody follows two that undo each other. */
    choices?: StepChoice[]
}

function ActionButton({label, className = 'btn btn-secondary', run, description}: NonNullable<StepContent['action']>) {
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

function Step({text, command, template, action, links}: StepContent) {
    return (
        <>
            <div className="instructions-step">
                <span>{text}</span>
                {links?.map((link) => (
                    <a key={link.url} className="btn" href={link.url} target="_blank" rel="noreferrer">{link.label}</a>
                ))}
            </div>
            {action && <ActionButton {...action}/>}
            {command && <CodeBox source={command} what="command"><code>{command}</code></CodeBox>}
            {template && (
                <CodeBox source={template} what="code">
                    <ReadOnlyOutputTemplateCode source={template} label="Output path template code"/>
                </CodeBox>
            )}
        </>
    )
}

function StepChoices({choices}: {choices: StepChoice[]}) {
    const name = useId()
    const [chosen, setChosen] = useState(0)
    return (
        <div className="instructions-choices" role="radiogroup" aria-label="Ways to do this step">
            {choices.map(({label, when, ...step}, index) => (
                <div key={label} className={`instructions-choice${index === chosen ? ' is-chosen' : ''}`}>
                    <label>
                        <input type="radio" name={name} checked={index === chosen} onChange={() => setChosen(index)}/>
                        <span><strong>{label}</strong><span className="instructions-choice-when">{when}</span></span>
                    </label>
                    {index === chosen && <div className="instructions-choice-step"><Step {...step}/></div>}
                </div>
            ))}
        </div>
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
                        <Step {...step}/>
                        {step.choices && <StepChoices choices={step.choices}/>}
                    </li>
                ))}
            </ol>
            {note && <p>{note}</p>}
        </details>
    )
}
