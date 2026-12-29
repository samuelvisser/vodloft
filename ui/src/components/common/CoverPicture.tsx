import type {ReactNode} from 'react'
import {useShownImage} from '../../lib/useShownImage'
import FittedArt from './FittedArt'

interface Props {
    src: string | undefined
    alt: string
    /** What shows instead when there is no picture, or it does not load. */
    fallback: ReactNode
}

/**
 * A page's large 16:9 picture, with its placeholder where the picture is missing or its link is broken. A portrait
 * picture is shown whole, the way a Library tile shows a poster.
 */
export default function CoverPicture({src, alt, fallback}: Props) {
    const shown = useShownImage(src)
    return shown
        ? <span className="cover-picture"><FittedArt key={shown} src={shown} alt={alt} frame="wide"/></span>
        : <>{fallback}</>
}
