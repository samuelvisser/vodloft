import {ReactNode, useState} from 'react'
import {Controller, UseFormReturn} from 'react-hook-form'
import Switch from 'react-switch'
import {useQueryClient} from '@tanstack/react-query'
import {z} from 'zod'
import ConfirmDialog from '../ConfirmDialog/ConfirmDialog'
import {apiJson} from '../../lib/api'
import {toast} from '../../lib/toast'
import {faIcon} from '../../icons/faIcon'
import StreamAddressField from './StreamAddressField'

const SignInPasswordSchema = z.object({signInPassword: z.string()})

type Props = {
    form: UseFormReturn<any>
    /** The start of the fields' ids, such as "webdav". */
    idPrefix: string
    /** What signs in, such as "media player". */
    app: string
    /** Why to sign in, under the switch. */
    help: ReactNode
    /** The profile as it is saved, for its password; a new profile has none yet. */
    saved?: {id: number, signInPassword: string}
}

/** The user name and password an app signs in to a stream profile with, instead of opening it by its address. */
export default function StreamSignInFields({form, idPrefix, app, help, saved}: Props) {
    const {control, register, watch, formState: {errors}} = form
    const qc = useQueryClient()
    const requireSignIn: boolean = watch('requireSignIn')
    const [confirmOpen, setConfirmOpen] = useState(false)
    const [regenerating, setRegenerating] = useState(false)

    const regenerate = async () => {
        if (!saved) return
        setConfirmOpen(false)
        setRegenerating(true)
        try {
            await apiJson(`/stream-profiles/${saved.id}/regenerate-password`, SignInPasswordSchema.parse, {method: 'POST'})
            await qc.invalidateQueries({queryKey: ['streamProfile']})
            await qc.invalidateQueries({queryKey: ['streamProfilesView']})
        } catch (exc) {
            toast.error(`Could not make a new password: ${exc instanceof Error ? exc.message : String(exc)}`)
        } finally {
            setRegenerating(false)
        }
    }

    return (
        <>
            <div className="form-row">
                <label htmlFor={`${idPrefix}-require-sign-in`}>Require user name and password</label>
                <Controller
                    control={control}
                    name="requireSignIn"
                    render={({field}) => (
                        <Switch
                            id={`${idPrefix}-require-sign-in`}
                            checked={!!field.value}
                            onChange={(checked) => field.onChange(checked)}
                            onColor="#0ea5e9"
                            offColor="#d1d5db"
                            uncheckedIcon={false}
                            checkedIcon={false}
                            aria-describedby={`${idPrefix}-require-sign-in-help`}
                        />
                    )}
                />
                <div className="help" id={`${idPrefix}-require-sign-in-help`}>{help}</div>
            </div>

            {requireSignIn && (
                <div className="form-row">
                    <label htmlFor={`${idPrefix}-sign-in-username`}>User name</label>
                    <input
                        id={`${idPrefix}-sign-in-username`}
                        className="input"
                        type="text"
                        autoComplete="off"
                        {...register('signInUsername')}
                        aria-invalid={!!errors.signInUsername}
                        aria-describedby={errors.signInUsername ? `${idPrefix}-sign-in-username-error` : `${idPrefix}-sign-in-username-help`}
                    />
                    {errors.signInUsername && (
                        <div id={`${idPrefix}-sign-in-username-error`} className="error" role="alert" aria-live="polite">
                            {String(errors.signInUsername.message)}
                        </div>
                    )}
                    <div className="help" id={`${idPrefix}-sign-in-username-help`}>
                        {saved
                            ? `What your ${app} signs in with, together with the password below.`
                            : `What your ${app} signs in with. VODLoft makes the password when you save.`}
                    </div>
                </div>
            )}

            {requireSignIn && saved && (
                <StreamAddressField
                    id={`${idPrefix}-sign-in-password`}
                    label="Password"
                    what="password"
                    value={saved.signInPassword}
                    onRegenerate={() => setConfirmOpen(true)}
                    regenerating={regenerating}
                    help="VODLoft made this password, so it is not one you use elsewhere. Keep it to yourself: with the user name, it opens this profile."
                />
            )}

            <ConfirmDialog
                open={confirmOpen}
                title="Regenerate password"
                onDismiss={() => setConfirmOpen(false)}
                icon={faIcon('fass', 'rotate')}
                iconTone="danger"
                confirmButton={{
                    label: 'Regenerate password',
                    onClick: regenerate,
                    icon: faIcon('fass', 'rotate'),
                    className: 'btn btn-danger',
                }}
            >
                <p>The current password stops working at once.</p>
                <p>Every {app} that signs in with it will need the new one.</p>
            </ConfirmDialog>
        </>
    )
}
