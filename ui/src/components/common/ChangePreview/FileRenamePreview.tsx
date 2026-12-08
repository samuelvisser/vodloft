import EffectsPreview from './EffectsPreview'

/** The rules a Local Media Profile names its files by, as its form is about to save them; left out, the saved ones. */
export type PathRulesDraft = {outputTemplate?: string, filenameRestrictionMode?: string}

/** Which downloaded files of a Local Media Profile get another path when its files are renamed, with the path each
 * has now and gets: under its own rules, or under the draft its form is about to save. ``draft`` null asks nothing,
 * such as while the dialog is closed. */
export default function FileRenamePreview({profileSlug, draft}: {profileSlug: string, draft: PathRulesDraft | null}) {
    return (
        <EffectsPreview
            path={`/local-media-profiles/${encodeURIComponent(profileSlug)}/rename-files/preview`}
            draft={draft === null ? null : JSON.stringify(draft)}
            nothing="Every downloaded file already has the path these rules give it."
            failure="VODLoft could not work out the new paths."
        />
    )
}
