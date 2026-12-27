import {useWatch, type UseFormReturn} from 'react-hook-form'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'

import {faIcon} from '../../icons/faIcon'
import {useLocalMediaProfileSites} from '../../lib/queries'
import {appliesToSites, profileSitesWithSetting, type LocalMediaProfileType} from '../../types/local_media_profile'
import ReadMore from '../../utils/ReadMore'
import './SiteSettingsSection.css'

const OPTIONS = {shouldDirty: true, shouldValidate: true} as const
export const MAX_CUT_CHAPTERS = 20

/** Whether one of the profile's Sites has chapters, so the section has something to show. */
export function useOffersChapters(form: UseFormReturn<any>, mode: LocalMediaProfileType): boolean {
    const [siteKeys, includeUpcomingSites] = useWatch({control: form.control, name: ['siteKeys', 'includeUpcomingSites']}) as [string[] | null, boolean]
    const {data: sites} = useLocalMediaProfileSites()
    const withChapters = profileSitesWithSetting(sites, mode, siteKeys, includeUpcomingSites, 'chapters')
    return withChapters.sites.length > 0 || withChapters.upcoming
}

/** Which chapters are cut out, in one line. */
export function chaptersSummary(cut: string[] | undefined): string {
    const count = (cut ?? []).length
    return count ? `${count} ${count === 1 ? 'title' : 'titles'} cut out` : 'None cut out'
}

/** Cut chapters out of the file by their title. Whether the file keeps chapters is in Files and metadata. */
export default function ChaptersSection({form, mode}: {form: UseFormReturn<any>; mode: LocalMediaProfileType}) {
    const {control, setValue, register, formState: {errors}} = form
    const [siteKeys, includeUpcomingSites, cut] = useWatch({
        control, name: ['siteKeys', 'includeUpcomingSites', 'cutChapters'],
    }) as [string[] | null, boolean, string[] | undefined]
    const {data: sites} = useLocalMediaProfileSites()
    const appliesTo = appliesToSites(sites, mode, profileSitesWithSetting(sites, mode, siteKeys, includeUpcomingSites, 'chapters'))
    const patterns = cut ?? []
    const fieldErrors = errors.cutChapters as any

    return (
        <>
            <div className="form-row">
                <label htmlFor="mp-cut-chapters-0">Cut out chapters by title</label>
                <div className="cut-chapters">
                    {patterns.map((_pattern, index) => (
                        <div key={index} className="cut-chapters__row">
                            <input
                                id={`mp-cut-chapters-${index}`}
                                className="input cut-chapters__input"
                                placeholder="^Sponsor"
                                spellCheck={false}
                                aria-invalid={!!fieldErrors?.[index]}
                                {...register(`cutChapters.${index}`)}
                            />
                            <button
                                type="button" className="btn btn-small" aria-label="Remove this title"
                                onClick={() => setValue('cutChapters', patterns.filter((_value, other) => other !== index), OPTIONS)}
                            >
                                <FontAwesomeIcon icon={faIcon('fass', 'trash')}/>
                            </button>
                            {fieldErrors?.[index]?.message && <div className="field-error">{String(fieldErrors[index].message)}</div>}
                        </div>
                    ))}
                    {patterns.length < MAX_CUT_CHAPTERS && (
                        <button
                            type="button" className="btn btn-small cut-chapters__add"
                            onClick={() => setValue('cutChapters', [...patterns, ''], {shouldDirty: true})}
                        >
                            <FontAwesomeIcon icon={faIcon('fass', 'plus')}/> Add a title
                        </button>
                    )}
                </div>
                {fieldErrors?.message && <div className="field-error">{String(fieldErrors.message)}</div>}
                <div className="help">
                    <ReadMore summary={`A chapter whose title matches is cut out of the file.${appliesTo ? ` ${appliesTo}` : ''}`}>
                        <p>Each line is a regular expression, matched anywhere in the chapter's title.
                            {' '}<code>^Sponsor</code> cuts chapters whose title starts with “Sponsor”; start with <code>(?i)</code> to ignore upper and lower case.
                            Cutting is final: the cut part isn't kept anywhere.</p>
                    </ReadMore>
                </div>
            </div>
        </>
    )
}
