import type {ReactNode} from 'react'
import Switch from 'react-switch'
import TimeInterval from '../../utils/TimeInterval'
import type {TimeUnit} from '../../utils/TimeInterval'
import SimpleSelect from '../common/SimpleSelect'
import type {SelectRegistry} from '../../utils/selectRegistry'
import NumberInput from '../common/NumberInput'
import Locked, {useLockedReason} from '../common/Locked'


export function SettingsSection({
    title,
    description,
    summaryExtra,
    children,
    className,
    bodyClassName = 'settings-grid',
    defaultOpen = true,
    open,
    onToggle,
}: {
    title: ReactNode
    description?: string
    /** Shown under the description, and still visible when the section is closed. */
    summaryExtra?: ReactNode
    children: ReactNode
    className?: string
    bodyClassName?: string
    defaultOpen?: boolean
    /** Opens or closes the section from outside, together with onToggle. */
    open?: boolean
    onToggle?: (open: boolean) => void
}) {
    return (
        <details className={`settings-disclosure${className ? ` ${className}` : ''}`} open={open ?? defaultOpen}
                 onToggle={onToggle ? (event) => onToggle(event.currentTarget.open) : undefined}>
            <summary>
                <span>
                    <strong>{title}</strong>
                    {description ? <small>{description}</small> : null}
                    {summaryExtra}
                </span>
            </summary>
            <div className={`${bodyClassName} settings-disclosure__body`}>{children}</div>
        </details>
    )
}

export function SettingsDisclosure({
    title,
    description,
    children,
}: {
    title: string
    description: string
    children: ReactNode
}) {
    return <SettingsSection title={title} description={description} defaultOpen={false}>{children}</SettingsSection>
}

function EnvironmentManagedNote({variable}: {variable: string}) {
    return (
        <div className="settings-field__environment-note">
            Managed by environment variable <code>{variable}</code>. Change or remove that environment override and restart VODLoft to edit this setting here.
        </div>
    )
}

function FieldShell({
    label,
    htmlFor,
    help,
    wide,
    environmentVariable,
    children,
}: {
    label: string
    htmlFor: string
    help?: ReactNode
    wide?: boolean
    environmentVariable?: string
    children: ReactNode
}) {
    return (
        <div className={`settings-field${wide ? ' settings-field--wide' : ''}${environmentVariable ? ' is-environment-managed' : ''}`}>
            <label htmlFor={htmlFor}>{label}</label>
            <Locked>{children}</Locked>
            {help ? <div className="settings-field__help">{help}</div> : null}
            {environmentVariable ? <EnvironmentManagedNote variable={environmentVariable} /> : null}
        </div>
    )
}

export function TextField({
    id,
    label,
    value,
    onChange,
    help,
    error,
    placeholder,
    wide,
    environmentVariable,
    inputType = 'text',
    autoComplete,
    disabled,
}: {
    id: string
    label: string
    value: string
    onChange: (value: string) => void
    disabled?: boolean
    help?: ReactNode
    error?: string
    placeholder?: string
    wide?: boolean
    environmentVariable?: string
    inputType?: 'text' | 'password' | 'time'
    autoComplete?: string
}) {
    const errorId = `${id}-errors`
    return (
        <FieldShell label={label} htmlFor={id} help={help} wide={wide} environmentVariable={environmentVariable}>
            <input
                id={id}
                className="input settings-input"
                type={inputType}
                value={value}
                placeholder={placeholder}
                autoComplete={autoComplete}
                disabled={disabled || Boolean(environmentVariable)}
                aria-invalid={Boolean(error)}
                aria-describedby={error ? errorId : undefined}
                onChange={(event) => onChange(event.target.value)}
            />
            {error ? (
                <div id={errorId} className="error" role="alert" aria-live="polite">
                    {error}
                </div>
            ) : null}
        </FieldShell>
    )
}

export function NumberField({
    id,
    label,
    value,
    onChange,
    help,
    error,
    min = 0,
    max,
    step = 1,
    unit,
    environmentVariable,
}: {
    id: string
    label: string
    value: number
    onChange: (value: number) => void
    help?: ReactNode
    error?: string
    min?: number
    max?: number
    step?: number
    unit?: string
    environmentVariable?: string
}) {
    const isValidNumber = Number.isFinite(value)
    const errorId = `${id}-errors`

    return (
        <FieldShell label={label} htmlFor={id} help={help} environmentVariable={environmentVariable}>
            <div className="settings-number-input">
                <NumberInput
                    id={id}
                    wrapperClassName="settings-input"
                    value={isValidNumber ? value : ''}
                    min={min}
                    max={max}
                    step={step}
                    disabled={Boolean(environmentVariable)}
                    aria-invalid={Boolean(error)}
                    aria-describedby={error ? errorId : undefined}
                    onChange={(event) => {
                        if (event.currentTarget.value === '') {
                            onChange(Number.NaN)
                            return
                        }
                        onChange(event.currentTarget.valueAsNumber)
                    }}
                />
                {unit ? <span>{unit}</span> : null}
            </div>
            {error ? (
                <div id={errorId} className="error" role="alert" aria-live="polite">
                    {error}
                </div>
            ) : null}
        </FieldShell>
    )
}

export function DurationField({
    id,
    label,
    value,
    backendUnit,
    onChange,
    help,
    error,
    step = 1,
    environmentVariable,
}: {
    id: string
    label: string
    value: number
    backendUnit: TimeUnit
    onChange: (value: number) => void
    help?: ReactNode
    error?: string
    step?: number
    environmentVariable?: string
}) {
    const errorId = `${id}-errors`

    return (
        <FieldShell
            label={label}
            htmlFor={`${id}-${backendUnit}`}
            help={help}
            environmentVariable={environmentVariable}
        >
            <TimeInterval
                idPrefix={id}
                value={value}
                backendUnit={backendUnit}
                onChange={onChange}
                step={step}
                disabled={Boolean(environmentVariable)}
                className="settings-time-interval"
                ariaInvalid={Boolean(error)}
                ariaDescribedBy={error ? errorId : undefined}
            />
            {error ? (
                <div id={errorId} className="error" role="alert" aria-live="polite">
                    {error}
                </div>
            ) : null}
        </FieldShell>
    )
}

export function SelectField({
    id,
    label,
    value,
    registry,
    onChange,
    help,
    error,
    environmentVariable,
    disabledOptions,
}: {
    id: string
    label: string
    value: string
    registry: SelectRegistry
    onChange: (value: string) => void
    help?: ReactNode
    error?: string
    environmentVariable?: string
    /** Choices that may not be picked now, each with why. */
    disabledOptions?: Partial<Record<string, string>>
}) {
    const locked = Boolean(useLockedReason())
    const errorId = `${id}-errors`
    return (
        <FieldShell label={label} htmlFor={id} help={help} environmentVariable={environmentVariable}>
            <SimpleSelect
                inputId={id}
                className="settings-select"
                registry={registry}
                value={value}
                isDisabled={Boolean(environmentVariable) || locked}
                aria-invalid={Boolean(error)}
                aria-describedby={error ? errorId : undefined}
                onChange={onChange}
                disabledOptions={disabledOptions}
            />
            {error ? (
                <div id={errorId} className="error" role="alert" aria-live="polite">
                    {error}
                </div>
            ) : null}
        </FieldShell>
    )
}

export function ToggleField({
    id,
    label,
    checked,
    onChange,
    help,
    wide,
    environmentVariable,
}: {
    id: string
    label: string
    checked: boolean
    onChange: (checked: boolean) => void
    help?: ReactNode
    wide?: boolean
    environmentVariable?: string
}) {
    const locked = Boolean(useLockedReason())
    const labelId = `${id}-label`
    return (
        <div className={`settings-field settings-toggle-field${wide ? ' settings-field--wide' : ''}${environmentVariable ? ' is-environment-managed' : ''}`}>
            <div className="settings-toggle-field__control">
                <div>
                    <label id={labelId} htmlFor={id}>{label}</label>
                    {help ? <div className="settings-field__help">{help}</div> : null}
                    {environmentVariable ? <EnvironmentManagedNote variable={environmentVariable} /> : null}
                </div>
                <Locked as="span" placement="below">
                    <Switch
                        id={id}
                        checked={checked}
                        disabled={Boolean(environmentVariable) || locked}
                        onChange={onChange}
                        onColor="#0ea5e9"
                        offColor="#94a3b8"
                        uncheckedIcon={false}
                        checkedIcon={false}
                        aria-labelledby={labelId}
                    />
                </Locked>
            </div>
        </div>
    )
}

export function SettingsLoading() {
    return (
        <div className="settings-loading" aria-label="Loading settings">
            <div className="settings-loading__line settings-loading__line--title" />
            <div className="settings-loading__line" />
            <div className="settings-loading__tabs" />
            <div className="settings-loading__card" />
        </div>
    )
}
