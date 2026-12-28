import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {faIcon} from '../../icons/faIcon'

/** What a collection without a picture shows in its place: a sign of its type, such as a note for Music. */
export default function CollectionArtPlaceholder({type}: {type: string}) {
    const icon = faIcon('fass', type === 'music' ? 'music' : type === 'series' ? 'tv' : 'podcast')
    return <span className="collection-art-placeholder"><FontAwesomeIcon icon={icon}/></span>
}
