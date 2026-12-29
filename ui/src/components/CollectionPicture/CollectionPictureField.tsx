import {useRef, useState} from 'react'
import {useQueryClient} from '@tanstack/react-query'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {faIcon} from '../../icons/faIcon'
import CollectionArtPlaceholder from '../CollectionArtPlaceholder/CollectionArtPlaceholder'
import {apiFetch, errorDetail} from '../../lib/api'
import {toImageUrl} from '../Episode/EpisodeCard'
import {CollectionReadSchema, type CollectionRead} from '../../types/schemas/collection'
import './CollectionPictureField.css'

/** The picture of a custom collection, which has no Site to give it one: the user's own, or else its default link's.
 *  A new picture is saved as soon as it is chosen, like a profile picture. */
export default function CollectionPictureField({collection}: {collection: CollectionRead}) {
    const qc = useQueryClient()
    const input = useRef<HTMLInputElement>(null)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const own = collection.thumbnailSquarePath?.startsWith('thumbnails/') ? collection.thumbnailSquarePath : null
    // As the Library's tile shows it.
    const shown = toImageUrl(
        collection.thumbnailSquarePath || collection.thumbnailPortraitPath || collection.thumbnailLandscapePath
        || collection.linkImagePath,
    )

    const send = async (init: RequestInit) => {
        setBusy(true)
        setError(null)
        try {
            const response = await apiFetch(`/collections/${encodeURIComponent(collection.slug)}/picture`, init)
            if (!response.ok) {
                setError(await errorDetail(response))
                return
            }
            qc.setQueryData(['collection', collection.slug], CollectionReadSchema.parse(await response.json()))
            await Promise.all([
                qc.invalidateQueries({queryKey: ['collections']}),
                qc.invalidateQueries({queryKey: ['collectionsView']}),
            ])
        } catch {
            setError('VODLoft could not be reached. Try again.')
        } finally {
            setBusy(false)
        }
    }
    const upload = async (file: File | undefined) => {
        if (!file) return
        await send({method: 'PUT', body: file, headers: {'Content-Type': 'application/octet-stream'}})
        if (input.current) input.current.value = ''
    }

    return (
        <div className="form-row">
            <label htmlFor="collection-picture">Picture</label>
            <div className="collection-picture-field">
                <span className="collection-picture-preview">
                    {shown
                        ? <img src={shown} alt=""/>
                        : <CollectionArtPlaceholder type={collection.type}/>}
                </span>
                <div className="collection-picture-actions">
                    <input
                        ref={input} id="collection-picture" className="sr-only" type="file" accept="image/*"
                        aria-describedby={error ? 'collection-picture-error' : 'collection-picture-help'}
                        aria-invalid={error ? true : undefined}
                        onChange={(event) => void upload(event.target.files?.[0])}
                    />
                    <button type="button" className="btn" disabled={busy} onClick={() => input.current?.click()}>
                        <FontAwesomeIcon icon={faIcon('fass', 'arrow-up-from-bracket')}/> {own ? 'Upload another' : 'Upload a picture'}
                    </button>
                    {own && (
                        <button type="button" className="btn" disabled={busy} onClick={() => void send({method: 'DELETE'})}>
                            Use the link's picture
                        </button>
                    )}
                </div>
            </div>
            {error && <div id="collection-picture-error" className="error" role="alert">{error}</div>}
            <div className="help" id="collection-picture-help">
                {own
                    ? 'Your own picture, shown in the Library, in podcast apps and on media servers. It is saved right away.'
                    : "The picture of its default link, which you choose in Seasons, or of that link's first video. Upload one of your own to show it instead; it is saved right away."}
            </div>
        </div>
    )
}
