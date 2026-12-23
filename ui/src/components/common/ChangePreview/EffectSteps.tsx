import type {ReactNode} from 'react'
import Switch from 'react-switch'

import {faIcon} from '../../../icons/faIcon'
import type {Noun} from '../../../lib/collectionWords'
import {capitalized} from '../../../types/creator'
import type {Effects, MovedPart, RenamedFiles} from '../../../types/schemas/change_preview'
import {changeItems, deletedFileItems, names, ProfileFileSteps, Step, titleItems, type StepItems} from './ChangeSteps'
import {PathPair} from './PathChangeList'

/** What a preview's words for its collection are: what it calls its seasons and episodes, and its videos, such as
 * an artist's tracks, where the change adds or drops them. */
export type EffectWords = {season: Noun, episode: Noun, videos?: string, video?: string}

/** Every effect of a change, one step each, in the same order and words wherever the change comes from: the seasons
 * it makes, what moves where, the episodes numbered again and what that does to the files, the files renamed, what
 * joins and leaves, what is deleted, and what Download Profiles do differently. A category the change does not touch
 * shows nothing. Show them inside ``Steps``, with steps of a form's own around them. */
export default function EffectSteps({effects, words, renumber = true, filesFollow = false, joiningFrom, renumberedDetail}: {
    effects: Effects
    words: EffectWords
    /** The user keeps the episodes' numbers: nothing is numbered again, nor renamed for it. */
    renumber?: boolean
    /** Files move, so they are renamed and rewritten also when the episodes keep their numbers. */
    filesFollow?: boolean
    /** Where the videos that join come from, such as the creator playlists. */
    joiningFrom?: string
    /** More about the episodes numbered again, such as how many become auxiliary. */
    renumberedDetail?: ReactNode
}) {
    const {season, episode} = words
    const videos = words.videos || episode.plural
    const renumbered = renumber ? effects.renumbered : []
    // Kept numbers rename and rewrite nothing, unless files moved, which go where the collection keeps them.
    const touched = renumber || filesFollow
    const removed = effects.downloads.filter((profile) => profile.removed > 0)
    const noLongerWanted = effects.downloads.filter((profile) => profile.noLongerWanted > 0)
    const newlyWanted = effects.downloads.filter((profile) => profile.newlyWanted > 0)
    return (
        <>
            {effects.newSeasons.length > 0 && (
                <Step
                    icon={faIcon('fass', 'folder-plus')} headline={`New ${season.plural}`} detail={`${names(effects.newSeasons)}.`}
                    value={effects.newSeasons.length}
                />
            )}
            {effects.alreadyWaiting.count > 0 && (
                <Step
                    icon={faIcon('fass', 'clock')} headline="Already waiting to move"
                    detail="Of the downloads that move, these already waited to move before your changes, such as after a creator moved them to another list. They move along when you save."
                    value={effects.alreadyWaiting.count} items={titleItems(effects.alreadyWaiting.examples)}
                />
            )}
            {effects.moved.map((part, index) => <MovedStep key={index} part={part} season={season.singular}/>)}
            {renumbered.length > 0 && (
                <Step
                    icon={faIcon('fass', 'list-ol')} headline={`${episode.Plural} get a new number`}
                    detail={renumberedDetail ?? null} value={renumbered.length} items={changeItems(renumbered)}
                />
            )}
            <ProfileFileSteps profiles={effects.profileFiles} renames={touched && renumber} rewrites={touched}/>
            {effects.renamed.map((files, index) => <RenamedStep key={index} files={files} alone={effects.renamed.length === 1}/>)}
            {effects.joining > 0 && (
                <Step
                    icon={faIcon('fass', 'arrow-right-to-bracket')} headline={`${capitalized(videos)} join the collection`}
                    detail={`New ${videos}${joiningFrom ? ` from the ${joiningFrom}` : ''}. ${joiningDetail(effects)}`}
                    value={effects.joining}
                />
            )}
            {effects.leaving.count > 0 && (
                <Step
                    icon={faIcon('fass', 'arrow-right-from-bracket')} headline={`${capitalized(videos)} leave the collection`}
                    detail="No setting you chose has them any more."
                    value={effects.leaving.count} items={titleItems(effects.leaving.examples)}
                />
            )}
            {effects.extra.count > 0 && (
                <Step
                    icon={faIcon('fass', 'clone')} headline={`Extra ${episode.plural} go`}
                    detail={`Each was a second ${episode.singular} of ${words.video ? `a ${words.video}` : 'a video'} that stays in another ${season.singular}.`}
                    value={effects.extra.count} items={titleItems(effects.extra.examples)}
                />
            )}
            {effects.deletedFiles.count > 0 && (
                <Step
                    icon={faIcon('fass', 'trash')} headline="Downloaded files will be deleted" danger
                    detail={deletedDetail(effects, episode)}
                    value={effects.deletedFiles.count}
                    items={effects.deletedFiles.files.length > 0
                        ? deletedFileItems(effects.deletedFiles.files) : titleItems(effects.deletedFiles.examples)}
                />
            )}
            {removed.map((profile) => (
                <Step
                    key={`removed-${profile.name}`} danger icon={faIcon('fass', 'triangle-exclamation')} headline="Downloads deleted"
                    detail={`${profile.name}'s filters leave them out after this change, and its cleanup deletes them.`}
                    value={profile.removed} items={titleItems(profile.removedTitles)}
                />
            ))}
            {noLongerWanted.map((profile) => (
                <Step
                    key={`out-${profile.name}`} icon={faIcon('fass', 'filter')} headline="No longer wanted"
                    detail={`They now fall outside the Download Profile filters for ${profile.name}. They stay on disk until you delete them.`}
                    value={profile.noLongerWanted}
                />
            ))}
            {newlyWanted.map((profile) => (
                <Step
                    key={`in-${profile.name}`} icon={faIcon('fass', 'download')} headline={`${capitalized(videos)} get downloaded`}
                    detail={`The Download Profile for ${profile.name} downloads them after saving, as its filters now want them.`}
                    value={profile.newlyWanted}
                />
            ))}
        </>
    )
}

/** What happens to the videos that join, beside what the steps of the Download Profiles say. */
function joiningDetail(effects: Effects): string {
    const unknown = effects.joiningUnknown > 0
        ? ` VODLoft could not look ${effects.joiningUnknown === effects.joining ? 'them' : `${effects.joiningUnknown} of them`} up yet: the Download Profiles decide about those once they are added.`
        : ''
    if (effects.downloads.some((profile) => profile.newlyWanted > 0)) return `What the Download Profiles download is below.${unknown}`
    if (unknown) return unknown.trim()
    return 'No Download Profile downloads them.'
}

/** Where the deleted files are: of the episodes that go, when the change drops episodes, and in which profiles. */
function deletedDetail(effects: Effects, episode: Noun): string | undefined {
    const profiles = effects.deletedFiles.profiles.length ? names(effects.deletedFiles.profiles) : ''
    if (effects.leaving.count > 0 || effects.extra.count > 0) return `Of the ${episode.plural} that go${profiles ? `, in ${profiles}` : ''}.`
    return profiles ? `In ${profiles}.` : undefined
}

/** Whether a change removes downloads, for a form that warns before it saves. */
export function effectsDelete(effects: Effects): boolean {
    return effects.deletedFiles.count > 0 || effects.downloads.some((profile) => profile.removed > 0)
}

/** The switch to number the episodes again after a change that moves them, or to keep their numbers. */
export function RenumberSwitch({renumber, onRenumber, words}: {renumber: boolean, onRenumber: (again: boolean) => void, words: EffectWords}) {
    const {season, episode} = words
    return (
        <label className="change-preview-order">
            <Switch
                checked={renumber}
                onChange={onRenumber}
                onColor="#0ea5e9" offColor="#d1d5db" uncheckedIcon={false} checkedIcon={false}
                height={18} width={34} handleDiameter={14}
            />
            <span>
                <b>Number the {episode.plural} again</b>
                <span className="help">
                    {renumber
                        ? `Numbers each ${season.singular} again, with the ${episode.plural} that moved in it.`
                        : `The ${episode.plural} keep their numbers.`}
                </span>
            </span>
        </label>
    )
}

/** The videos of one list that move to another season. */
function MovedStep({part, season}: {part: MovedPart, season: string}) {
    const what = part.count === 1 ? part.names.singular : part.names.plural
    const files = part.filesMoved > 0
        ? ` ${part.filesMoved === 1 ? 'Its file moves' : `Their ${part.filesMoved.toLocaleString()} files move`} into its folder, without downloading ${part.filesMoved === 1 ? 'it' : 'them'} again.` : ''
    // The list they are of, unless that is what they are called already.
    const label = part.label.toLocaleLowerCase() === part.names.plural.toLocaleLowerCase() ? '' : `${part.label}.`
    return (
        <Step
            icon={faIcon('fass', 'arrow-right-arrow-left')}
            headline={`${capitalized(what)} ${part.count === 1 ? 'moves' : 'move'} to the ${season} ${part.toSeason}`}
            detail={`${label}${files}`.trim() || undefined}
            value={part.count}
            items={part.files.length > 0 ? fileItems(part.files, 'Worked out when the move runs') : titleItems(part.examples)}
        />
    )
}

/** The files of one collection that get another name or folder where they are. */
function RenamedStep({files, alone}: {files: RenamedFiles, alone: boolean}) {
    return (
        <Step
            icon={faIcon('fass', 'file-pen')}
            headline={alone ? 'Files get a new path' : `Files of ${files.collection} get a new path`}
            detail={alone ? `${files.collection}.` : undefined}
            value={files.count} items={fileItems(files.files, 'Worked out when renaming runs')}
        />
    )
}

/** Files with the path each has now and gets. */
function fileItems(files: RenamedFiles['files'], later: string): StepItems {
    return {
        count: files.length,
        className: 'path-change-list',
        render: (index) => {
            const file = files[index]
            return (
                <PathPair
                    change={{
                        key: index, from: file.fromPath, to: file.toPath, header: <b>{file.title}</b>,
                        toNote: file.toPath === null ? later : undefined,
                    }}
                    fromLabel="Now" toLabel="After"
                />
            )
        },
    }
}
