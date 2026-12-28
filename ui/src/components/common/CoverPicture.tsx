import type {ReactNode} from 'react'
import {useShownImage} from '../../lib/useShownImage'

interface Props {
    src: string | undefined
    alt: string
    /** What shows instead when there is no picture, or it does not load. */
    fallback: ReactNode
}

/** A page's large picture, with its placeholder where the picture is missing or its link is broken. */
export default function CoverPicture({src, alt, fallback}: Props) {
    const shown = useShownImage(src)
    return shown ? <img src={shown} alt={alt}/> : <>{fallback}</>
}
