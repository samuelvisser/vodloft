import {useCallback, useEffect, useState, type CSSProperties} from 'react'

/** How the picture compares to its frame: about as wide (it fills the frame), narrower or wider. */
type Shape = 'fills' | 'narrower' | 'wider'
type EdgeColors = {left: string, right: string, top: string, bottom: string}

/** The frame's own shape: a square tile, or a 16:9 video thumbnail. */
export type Frame = 'square' | 'wide'
const FRAME_RATIO: Record<Frame, number> = {square: 1, wide: 16 / 9}

// Artwork within this much of its frame's ratio fills the frame; anything further off is shown whole.
const FILL_MIN = 0.85
const FILL_MAX = 1.18

function shapeOf(image: HTMLImageElement, frame: Frame): Shape {
    const ratio = image.naturalWidth / image.naturalHeight / FRAME_RATIO[frame]
    if (ratio < FILL_MIN) return 'narrower'
    if (ratio > FILL_MAX) return 'wider'
    return 'fills'
}

// One sample per image URL for the whole session: tiles remount on every filter change.
const edgeColorCache = new Map<string, Promise<EdgeColors | null>>()
const SAMPLE_SIZE = 32
const STRIP = 2

function sampleEdgeColors(image: HTMLImageElement): EdgeColors | null {
    const canvas = document.createElement('canvas')
    canvas.width = SAMPLE_SIZE
    canvas.height = SAMPLE_SIZE
    const context = canvas.getContext('2d', {willReadFrequently: true})
    if (!context) return null
    context.drawImage(image, 0, 0, SAMPLE_SIZE, SAMPLE_SIZE)
    const average = (x: number, y: number, width: number, height: number) => {
        const data = context.getImageData(x, y, width, height).data
        let red = 0, green = 0, blue = 0
        for (let i = 0; i < data.length; i += 4) {
            red += data[i]
            green += data[i + 1]
            blue += data[i + 2]
        }
        const pixels = data.length / 4
        return `rgb(${Math.round(red / pixels)}, ${Math.round(green / pixels)}, ${Math.round(blue / pixels)})`
    }
    try {
        return {
            left: average(0, 0, STRIP, SAMPLE_SIZE),
            right: average(SAMPLE_SIZE - STRIP, 0, STRIP, SAMPLE_SIZE),
            top: average(0, 0, SAMPLE_SIZE, STRIP),
            bottom: average(0, SAMPLE_SIZE - STRIP, SAMPLE_SIZE, STRIP),
        }
    } catch {
        // The image host sent no CORS headers, so the browser will not let us read its pixels.
        return null
    }
}

function edgeColors(src: string): Promise<EdgeColors | null> {
    let pending = edgeColorCache.get(src)
    if (!pending) {
        pending = new Promise((resolve) => {
            // A separate CORS request: the visible <img> must not need CORS to load.
            const probe = new Image()
            probe.crossOrigin = 'anonymous'
            probe.onload = () => resolve(sampleEdgeColors(probe))
            probe.onerror = () => resolve(null)
            probe.src = src
        })
        edgeColorCache.set(src, pending)
    }
    return pending
}

/**
 * A picture in a frame of a fixed shape: a square Library tile, or a 16:9 video thumbnail. A picture
 * of about the frame's shape fills it. Any other picture is shown whole, on the colour of its own
 * edges, so a poster or a portrait video stands upright and a wide thumbnail sits across the middle.
 * When the image host does not allow reading those colours, a blurred copy of the picture fills the
 * frame instead. It fills the nearest positioned parent, which gives the frame its shape.
 */
export default function FittedArt({src, frame, alt = ''}: {src: string, frame: Frame, alt?: string}) {
    const [shape, setShape] = useState<Shape | null>(null)
    const [edges, setEdges] = useState<EdgeColors | null | undefined>(undefined)

    // Callers key this component by src, so a new image starts from a fresh state.
    useEffect(() => {
        if (!shape || shape === 'fills') return
        let current = true
        edgeColors(src).then((colors) => {
            if (current) setEdges(colors)
        })
        return () => {
            current = false
        }
    }, [shape, src])

    const measure = useCallback((image: HTMLImageElement | null) => {
        if (image?.complete && image.naturalWidth) setShape(shapeOf(image, frame))
    }, [frame])

    let background: CSSProperties | undefined
    if (edges && shape === 'narrower') background = {background: `linear-gradient(90deg, ${edges.left} 50%, ${edges.right} 50%)`}
    if (edges && shape === 'wider') background = {background: `linear-gradient(180deg, ${edges.top} 50%, ${edges.bottom} 50%)`}

    return (
        <span className={`fitted-art${shape ? ` is-${shape}` : ''}`} style={background}>
            {edges === null && (
                <img className="fitted-art-backdrop" src={src} alt="" aria-hidden="true" loading="lazy" decoding="async"/>
            )}
            <img
                ref={measure}
                className="fitted-art-image"
                src={src}
                alt={alt}
                loading="lazy"
                decoding="async"
                onLoad={(event) => setShape(shapeOf(event.currentTarget, frame))}
            />
        </span>
    )
}
