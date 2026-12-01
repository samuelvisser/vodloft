import {useEffect, useState} from 'react'
import Switch from 'react-switch'
import {toast} from '../../lib/toast'

import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import {faIcon} from '../../icons/faIcon'
import {apiUrl} from '../../lib/api'
import {usePreview} from '../../lib/usePreview'
import {OperationStartError, useStartOperation} from '../../lib/operations'
import {episodeIdentifierRegFor, EpisodeOrderReg, type EpisodeIdentifierValue, type EpisodeOrderValue} from '../../types/collection'
import {ChangeChips, ChangeList, ProfileFileSteps, Step, Steps} from '../common/ChangePreview/ChangeSteps'
import './ChangeIdentificationDialog.css'
import {collectionWords, CollectionWords} from '../../lib/collectionWords'

import {CollectionIdentificationPreviewSchema} from '../../types/schemas/collection'
import {nameInText} from '../../lib/nameInText'
import LoadingNote from '../common/LoadingNote'

type Props = {
    open: boolean
    collectionSlug: string
    collectionTitle: string
    /** The identification the collection has now, and the one picked. */
    current: EpisodeIdentifierValue
    target: EpisodeIdentifierValue | null
    /** The collection's type, which names its identifications: "By album" for Music. */
    collectionType?: string
    episodeOrder: EpisodeOrderValue
    onDismiss: () => void
    /** The change started: its operation shows on the collection page. */
    onStarted: () => void
    /** What the collection calls its seasons and episodes, such as albums and tracks. */
    words?: CollectionWords
}

const how = (target: EpisodeIdentifierValue, words: CollectionWords) => ({
    date_based: 'by date',
    numbered: 'by number',
    seasonal: `by ${words.season.singular} and ${words.episode.singular}`,
})[target]

function defaultOrder(identification: EpisodeIdentifierValue): EpisodeOrderValue {
    return identification === 'seasonal' ? 'oldest_first' : 'newest_first'
}


/** Asks before a collection numbers its episodes another way, saying what that does to its files and profiles. */
export default function ChangeIdentificationDialog({
    open, collectionSlug, collectionTitle, current, target, collectionType, episodeOrder, onDismiss, onStarted, words = collectionWords(null),
}: Props) {
    const {season, episode} = words
    const startOperation = useStartOperation()
    const [error, setError] = useState<string | null>(null)
    const suggestedOrder = target ? defaultOrder(target) : episodeOrder
    // The order follows the identification when the collection still lists its episodes the default way.
    const offerOrder = target !== null && suggestedOrder !== episodeOrder
    const [switchOrder, setSwitchOrder] = useState(true)

    useEffect(() => {
        if (open) {
            setError(null)
            setSwitchOrder(episodeOrder === defaultOrder(current))
        }
    }, [open, target, episodeOrder, current])

    const {data: preview, isLoading, isError} = usePreview({
        key: ['collection', collectionSlug, 'identificationPreview'],
        draft: open ? target : null,
        settleMs: 0,
        request: (identifier, signal) => fetch(
            `${apiUrl()}/collections/${encodeURIComponent(collectionSlug)}/episode-identification?episodeIdentifier=${identifier}`,
            {signal, credentials: 'include'},
        ),
        schema: CollectionIdentificationPreviewSchema,
        failure: 'Could not look up what the change does',
        // While VODLoft works on the collection the change waits; it can start once that is done.
        busy: (found) => !!found.busy,
    })

    const confirm = async () => {
        if (!target || !preview || preview.busy) return
        setError(null)
        try {
            await startOperation(`${apiUrl()}/collections/${encodeURIComponent(collectionSlug)}/episode-identification`, {
                method: 'PUT',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    episodeIdentifier: target,
                    episodeOrder: offerOrder && switchOrder ? suggestedOrder : null,
                }),
            })
            toast.success(`Numbering the ${episode.plural} of ${nameInText(collectionTitle)} ${how(target, words)}`)
            onStarted()
        } catch (caught) {
            setError(caught instanceof OperationStartError ? caught.message : `Could not change the ${episode.singular} identification`)
        }
    }

    const files = preview?.profiles.reduce((sum, profile) => sum + profile.filesRenamed, 0) ?? 0
    const removed = preview?.downloadProfiles.filter((profile) => profile.removed > 0) ?? []
    const noLongerWanted = preview?.downloadProfiles.filter((profile) => profile.noLongerWanted > 0) ?? []
    const newlyWanted = preview?.downloadProfiles.filter((profile) => profile.newlyWanted > 0) ?? []

    return (
        <ConfirmDialog
            open={open && target !== null}
            title={target ? `Number the ${episode.plural} ${how(target, words)}?` : ''}
            onDismiss={onDismiss}
            icon={faIcon('fass', 'list-ol')}
            iconTone={removed.length > 0 ? 'danger' : 'default'}
            className="change-preview change-identification-dialog"
            confirmButton={{
                // Where "Renumber and rename" would not fit on one line, the button only says "Renumber".
                label: files > 0
                    ? <span>Renumber<span className="change-identification-and-rename"> and rename</span></span>
                    : 'Renumber',
                onClick: confirm,
                className: removed.length > 0 ? 'btn btn-danger' : 'btn btn-primary',
                disabled: !preview || !!preview.busy,
            }}
        >
            {isLoading && (
                <LoadingNote>
                    Looking at what changes…
                </LoadingNote>
            )}
            {isError && <p className="error" role="alert">VODLoft could not look up what the change does.</p>}
            {preview && target && (
                <>
                    <ChangeChips
                        before={episodeIdentifierRegFor(collectionType).getLabelLoose(current)}
                        after={episodeIdentifierRegFor(collectionType).getLabelLoose(target)}
                    />
                    {preview.episodesRenumbered === 0 && <p>The {episode.plural} of {nameInText(collectionTitle)} keep their numbers.</p>}
                    <Steps>
                        {preview.episodesRenumbered > 0 && (
                            <Step
                                icon={faIcon('fass', 'list-ol')}
                                headline={`${episode.Plural} get a new number`}
                                detail={`of ${words.count(preview.episodes)}${preview.becomeAuxiliary > 0 ? `; ${preview.becomeAuxiliary.toLocaleString()} become auxiliary` : ''}`}
                                value={preview.episodesRenumbered}
                            >
                                {preview.changes.length > 0 && <ChangeList changes={preview.changes}/>}
                            </Step>
                        )}
                        <ProfileFileSteps profiles={preview.profiles}/>
                        {removed.map((profile) => (
                            <Step
                                key={`removed-${profile.name}`}
                                danger
                                icon={faIcon('fass', 'triangle-exclamation')}
                                headline="Downloads deleted"
                                detail={`${profile.name}'s filters leave them out with the new numbers.`}
                                value={profile.removed}
                            />
                        ))}
                        {noLongerWanted.map((profile) => (
                            <Step
                                key={`out-${profile.name}`}
                                icon={faIcon('fass', 'filter')}
                                headline="No longer wanted"
                                detail={`They now fall outside the Download Profile filters for ${profile.name}. They stay on disk until you delete them.`}
                                value={profile.noLongerWanted}
                            />
                        ))}
                        {newlyWanted.map((profile) => (
                            <Step
                                key={`in-${profile.name}`}
                                icon={faIcon('fass', 'download')}
                                headline="Newly wanted"
                                detail={`${profile.name} downloads them with the new numbers.`}
                                value={profile.newlyWanted}
                            />
                        ))}
                    </Steps>
                    {offerOrder && (
                        <label className="change-preview-order">
                            <Switch
                                checked={switchOrder}
                                onChange={setSwitchOrder}
                                onColor="#0ea5e9" offColor="#d1d5db" uncheckedIcon={false} checkedIcon={false}
                                height={18} width={34} handleDiameter={14}
                            />
                            <span>
                                <b>List the {episode.plural} {EpisodeOrderReg.getLabelLoose(suggestedOrder).toLowerCase()}</b>
                                <span className="help">
                                    {target === 'seasonal'
                                        ? `A seasonal collection usually starts each ${season.singular} at its first ${episode.singular}.`
                                        : `A collection numbered this way usually lists its newest ${episode.singular} first.`}
                                </span>
                            </span>
                        </label>
                    )}
                    {preview.busy && <p className="error" role="alert">{preview.busy}</p>}
                    {error && <p className="error" role="alert">{error}</p>}
                </>
            )}
        </ConfirmDialog>
    )
}
