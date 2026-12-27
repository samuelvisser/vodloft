import {useMemo} from 'react'
import {Controller, useForm, useWatch} from 'react-hook-form'
import {z} from 'zod'
import {zodResolver} from '@hookform/resolvers/zod'
import Switch from 'react-switch'
import {useQueryClient} from '@tanstack/react-query'
import toast from '../../lib/toast'

import {SegmentedOptions} from '../SegmentedOptions'
import SimpleSelect from '../common/SimpleSelect'
import {AREAS, LEVELS, type Area, type Level} from '../../lib/access'
import {AREA_LABELS, describeAccess, levelLabel} from '../../lib/accessLabels'
import {USERS_KEY, usersRequest} from '../../lib/users'
import {useSiteChoices} from '../../lib/queries'
import {SiteRulesSchema, siteAllowed, withOtherSites, withSite} from '../../lib/siteRules'
import SiteIcon from '../common/SiteIcon'
import {buildServerAwareSubmit} from '../../utils/buildServerAwareSubmit'
import {createSelectRegistry} from '../../utils/selectRegistry'
import {hashPasswordForAdminAuth} from '../../utils/security/adminAuth'
import type {AccessOptionsRead, UserAccessInput, UserRead} from '../../types/schemas/user'

const UserEditorSchema = z.object({
    username: z.string().trim().regex(/^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$/, 'Use 2 to 64 letters, digits, dots, dashes or underscores, starting with a letter or digit'),
    password: z.string(),
    templateKey: z.string().nullable(),
    levels: z.record(z.string(), z.enum(LEVELS)),
    allSites: z.boolean(),
    sites: SiteRulesSchema,
    membersOnly: z.boolean(),
    deleteFiles: z.boolean(),
})
type UserEditorValues = z.infer<typeof UserEditorSchema>
// The first password is one-time: the server makes them choose their own at sign-in. The server only gets its hash,
// so its length is checked here.
const NewUserSchema = UserEditorSchema.extend({password: z.string().min(7, 'Use at least 7 characters')})

type Props = {
    user: UserRead | null
    options: AccessOptionsRead
    onDone: () => void
}

export function toAccessInput(values: UserEditorValues): UserAccessInput {
    return {
        templateKey: values.templateKey,
        levels: values.levels,
        sites: values.allSites ? null : values.sites,
        membersOnly: values.membersOnly,
        deleteFiles: values.deleteFiles,
    }
}

/** Create or change a user: template, a level per area, the Sites they may use, and the summary in words. */
export default function UserEditor({user, options, onDone}: Props) {
    const queryClient = useQueryClient()
    // Only the Sites added to VODLoft get a switch of their own; any other Site follows "Other sites".
    const {data: siteChoices = []} = useSiteChoices()
    const sites = useMemo(() => siteChoices.filter((site) => site.added), [siteChoices])
    const creating = user === null
    const downloader = options.templates.find((template) => template.key === 'downloader') ?? options.templates[0]

    const form = useForm<UserEditorValues>({
        resolver: zodResolver(creating ? NewUserSchema : UserEditorSchema),
        values: {
            username: user?.username ?? '',
            password: '',
            templateKey: user ? user.templateKey : downloader.key,
            levels: user ? {...user.levels} : {...downloader.levels},
            allSites: user ? user.sites === null : true,
            sites: user?.sites ?? {sites: {}, otherSites: false},
            membersOnly: user?.membersOnly ?? false,
            deleteFiles: user ? user.deleteFiles : downloader.deleteFiles,
        },
        resetOptions: {keepDirtyValues: true},
        shouldFocusError: true,
    })
    const {control, register, setValue, getValues, formState: {errors, isSubmitting}} = form
    const watched = useWatch({control}) as UserEditorValues
    const administrator = watched.levels?.users === 'manage'

    const templateRegistry = useMemo(() => createSelectRegistry(
        'AccessTemplate',
        Object.fromEntries(options.templates.map((template) => [template.key, {label: template.name}])),
        options.templates.map((template) => template.key),
    ), [options.templates])
    const currentTemplate = options.templates.find((template) => template.key === watched.templateKey)

    const pickTemplate = (key: string) => {
        const template = options.templates.find((entry) => entry.key === key)
        if (!template) return
        setValue('templateKey', key, {shouldDirty: true})
        setValue('levels', {...template.levels}, {shouldDirty: true})
        setValue('deleteFiles', template.deleteFiles, {shouldDirty: true})
    }

    const setLevel = (area: Area, level: Level) => {
        const levels = {...getValues('levels'), [area]: level}
        setValue('levels', levels, {shouldDirty: true})
        // The template name only stays while the list still matches it.
        const key = getValues('templateKey')
        const template = options.templates.find((entry) => entry.key === key)
        if (template && AREAS.some((name) => (template.levels[name] ?? 'none') !== (levels[name] ?? 'none'))) {
            setValue('templateKey', null, {shouldDirty: true})
        }
    }

    const onSubmit = buildServerAwareSubmit<UserEditorValues>(
        form,
        async (values) => {
            const access = toAccessInput(values)
            if (creating) {
                return usersRequest('', 'POST', {
                    username: values.username.trim(),
                    passwordHash: await hashPasswordForAdminAuth(values.password),
                    access,
                })
            }
            return usersRequest(`/${user.id}`, 'PATCH', {username: values.username.trim(), access})
        },
        {
            successStatuses: [200, 201],
            fieldAlias: {passwordHash: 'password'},
            rootServerValidationMessage: creating ? 'The user was not created.' : 'Your changes were not saved.',
            onSuccess: async () => {
                await queryClient.invalidateQueries({queryKey: USERS_KEY})
                toast.success(creating ? 'User created. Give them their one-time password.' : 'User saved')
                onDone()
            },
        },
    )

    const summary = describeAccess(toAccessInput(watched), sites, watched.username?.trim() || 'This user')
    const shownKeys = sites.map((site) => site.key)
    const siteRules = watched.sites ?? {sites: {}, otherSites: false}
    const setSiteRules = (rules: UserEditorValues['sites']) => setValue('sites', rules, {shouldDirty: true})
    const groups = [...new Set(AREAS.map((area) => AREA_LABELS[area].group))]

    return (
        <form className="form user-editor" onSubmit={onSubmit} noValidate>
            <div className="user-editor__heading">
                <h2>{creating ? 'Add user' : `Edit ${user.username}`}</h2>
                {currentTemplate ? null : <span className="user-editor__customised">Customised</span>}
            </div>
            {errors.root && <div className="form-error-card" role="alert" aria-live="polite">{String(errors.root.message)}</div>}

            <div className="user-editor__columns">
                <div className="user-editor__main">
                    <div className="form-row">
                        <label htmlFor="user-username">Username</label>
                        <input id="user-username" className="input" autoComplete="off" autoCapitalize="none" {...register('username')} />
                        {errors.username && <div className="error" role="alert">{String(errors.username.message)}</div>}
                    </div>
                    {creating && (
                        <div className="form-row">
                            <label htmlFor="user-password">One-time password</label>
                            <input id="user-password" className="input" type="text" autoComplete="off" {...register('password')} />
                            <small className="user-editor__help">They choose their own password the first time they sign in.</small>
                            {errors.password && <div className="error" role="alert">{String(errors.password.message)}</div>}
                        </div>
                    )}
                    <div className="form-row">
                        <label htmlFor="user-template">Template</label>
                        <SimpleSelect
                            inputId="user-template"
                            registry={templateRegistry}
                            value={watched.templateKey}
                            placeholder={currentTemplate ? undefined : 'Customised'}
                            onChange={pickTemplate}
                        />
                        <small className="user-editor__help">Picking a template fills in the list below; you can change any line after.</small>
                    </div>

                    <table className="user-editor__levels">
                        <tbody>
                            {groups.map((group) => (
                                <FragmentRows key={group} group={group}>
                                    {AREAS.filter((area) => AREA_LABELS[area].group === group).map((area) => {
                                        const offered = options.areas.find((entry) => entry.area === area)?.levels ?? LEVELS
                                        const forced = administrator && area !== 'users'
                                        return (
                                            <tr key={area}>
                                                <th scope="row">
                                                    <span>{AREA_LABELS[area].label}</span>
                                                    <small>{AREA_LABELS[area].help}</small>
                                                </th>
                                                <td>
                                                    <SegmentedOptions<string>
                                                        name={`level-${area}`}
                                                        ariaLabel={AREA_LABELS[area].label}
                                                        value={forced ? offered[offered.length - 1] : (watched.levels?.[area] ?? 'none')}
                                                        disabled={forced}
                                                        onChange={(value) => setLevel(area, value as Level)}
                                                        options={offered.map((level) => ({value: level, label: levelLabel(area, level as Level)}))}
                                                    />
                                                </td>
                                            </tr>
                                        )
                                    })}
                                </FragmentRows>
                            ))}
                        </tbody>
                    </table>
                    <label className="user-editor__switch">
                        <Controller
                            control={control}
                            name="deleteFiles"
                            render={({field}) => (
                                <Switch checked={administrator || field.value} disabled={administrator} onChange={field.onChange} height={20} width={40} />
                            )}
                        />
                        <span>May delete downloaded files from disk</span>
                    </label>
                </div>

                <aside className="user-editor__side">
                    <h3>Sites {watched.username?.trim() || 'this user'} may use</h3>
                    {administrator ? (
                        <p className="user-editor__help">Administrators may use every site.</p>
                    ) : (
                        <>
                            <Controller
                                control={control}
                                name="allSites"
                                render={({field}) => (
                                    <SegmentedOptions<string>
                                        name="all-sites"
                                        ariaLabel="Sites"
                                        value={field.value ? 'all' : 'some'}
                                        onChange={(value) => field.onChange(value === 'all')}
                                        options={[{value: 'all', label: 'Every site'}, {value: 'some', label: 'Only these'}]}
                                    />
                                )}
                            />
                            {!watched.allSites && (
                                <div className="user-editor__sites">
                                    {sites.map((site) => (
                                        <label className="user-editor__switch" key={site.key}>
                                            <Switch
                                                checked={siteAllowed(siteRules, site.key)}
                                                onChange={(allowed) => setSiteRules(withSite(siteRules, shownKeys, site.key, allowed))}
                                                height={20} width={40}
                                            />
                                            <span className="user-editor__site"><SiteIcon site={site}/><b>{site.name}</b></span>
                                        </label>
                                    ))}
                                    <label className="user-editor__switch">
                                        <Switch
                                            checked={siteRules.otherSites}
                                            onChange={(allowed) => setSiteRules(withOtherSites(siteRules, shownKeys, allowed))}
                                            height={20} width={40}
                                        />
                                        <span>
                                            <b>Other sites</b>
                                            <small>Links to sites that are not listed above, including sites you add later.</small>
                                        </span>
                                    </label>
                                </div>
                            )}
                            {errors.sites?.message && <div className="error" role="alert">{String(errors.sites.message)}</div>}
                            <label className="user-editor__switch user-editor__members">
                                <Controller
                                    control={control}
                                    name="membersOnly"
                                    render={({field}) => <Switch checked={field.value} onChange={field.onChange} height={20} width={40} />}
                                />
                                <span>
                                    Members-only media
                                    <small>Uses the memberships of the accounts signed in under Settings › Sites.</small>
                                </span>
                            </label>
                        </>
                    )}
                    <div className="user-editor__summary" aria-live="polite">
                        <h3>In words</h3>
                        {summary.map((line) => <p key={line}>{line}</p>)}
                    </div>
                </aside>
            </div>

            <div className="actions">
                <button type="button" className="btn" onClick={onDone}>Cancel</button>
                <button type="submit" className="btn btn-primary" disabled={isSubmitting}>{creating ? 'Create user' : 'Save'}</button>
            </div>
        </form>
    )
}

function FragmentRows({group, children}: {group: string, children: React.ReactNode}) {
    return (
        <>
            <tr className="user-editor__group"><th colSpan={2}>{group}</th></tr>
            {children}
        </>
    )
}
