import {useEffect, useState} from 'react'

/** A phone-sized window, where dialogs fill the screen and pages fold their navigation away. */
export function useNarrow(query = '(max-width: 640px)') {
    const [matches, setMatches] = useState(() => window.matchMedia?.(query).matches ?? false)
    useEffect(() => {
        const media = window.matchMedia?.(query)
        if (!media) return
        const changed = () => setMatches(media.matches)
        changed()
        media.addEventListener('change', changed)
        return () => media.removeEventListener('change', changed)
    }, [query])
    return matches
}
