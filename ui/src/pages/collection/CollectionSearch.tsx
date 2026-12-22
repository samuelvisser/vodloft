import {useEffect, useRef} from 'react'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {faIcon} from '../../icons/faIcon'
import {ClearInputButton} from '../../components/common/ClearInputButton'

type CollectionSearchButtonProps = {
    /** Read out as the button's name and shown as its tooltip, such as "Search episodes". */
    label: string
    onOpen: () => void
}

/** The collection page's search while it is folded away: a button among the page's actions. */
export function CollectionSearchButton({label, onOpen}: CollectionSearchButtonProps) {
    return (
        <button type="button" className="btn collection-search-button" onClick={onOpen} aria-label={label} title={label}>
            <FontAwesomeIcon icon={faIcon('fass', 'magnifying-glass')} aria-hidden="true"/>
        </button>
    )
}

type CollectionSearchFieldProps = {
    /** Shown in the empty field, and read out as its name. */
    label: string
    value: string
    onChange: (value: string) => void
    /** Folds the search back into its button; the field is empty by then. */
    onClose: () => void
    /** Shown beside the field, such as how many episodes match. */
    count?: string
}

/**
 * The collection page's search, opened from its button. Clearing it, with its "×" or Escape, or leaving it empty,
 * folds it back into the button.
 */
export function CollectionSearchField({label, value, onChange, onClose, count}: CollectionSearchFieldProps) {
    const inputRef = useRef<HTMLInputElement | null>(null)
    // Opened by its button, the field takes the focus at once, so the user can type straight away.
    useEffect(() => {
        if (!value) inputRef.current?.focus()
        // Only when the field opens: a search kept in the address opens it without taking the focus.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [])

    const clear = () => {
        onChange('')
        onClose()
    }

    return (
        <div className="collection-search" role="search">
            <label className="browse-search collection-search-field has-clear-button">
                <span className="sr-only">{label}</span>
                <FontAwesomeIcon icon={faIcon('fass', 'magnifying-glass')} aria-hidden="true"/>
                <input
                    ref={inputRef}
                    type="search"
                    enterKeyHint="search"
                    value={value}
                    onChange={(event) => onChange(event.target.value)}
                    onKeyDown={(event) => {
                        if (event.key === 'Escape') {
                            event.preventDefault()
                            clear()
                        }
                    }}
                    onBlur={(event) => {
                        // Leaving an empty field, but not for its own clear button, folds it away.
                        if (!event.currentTarget.value.trim() && !event.currentTarget.parentElement?.contains(event.relatedTarget)) clear()
                    }}
                    placeholder={label}
                />
                {value && <ClearInputButton label="Clear the search" onClear={clear}/>}
            </label>
            {count && <span className="collection-search-count" role="status">{count}</span>}
        </div>
    )
}
