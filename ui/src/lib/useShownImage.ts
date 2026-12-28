import {useEffect, useState} from 'react'

/**
 * The picture at `url`, or undefined when there is none or the browser could not load it, such as a link the Site no
 * longer serves. A page then shows its placeholder rather than an empty picture or its alt text.
 */
export function useShownImage(url: string | undefined): string | undefined {
    const [failed, setFailed] = useState<string | null>(null)
    useEffect(() => {
        if (!url) return
        let current = true
        const image = new Image()
        image.onerror = () => {
            if (current) setFailed(url)
        }
        image.src = url
        return () => {
            current = false
            image.onerror = null
        }
    }, [url])
    return url && url !== failed ? url : undefined
}
