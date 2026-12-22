import type {InstructionStep} from '../components/common/Instructions'
import type {FileAccess} from '../types/schemas/file_access'

/** A path as one word of a shell command, whatever is in its name. */
function quoted(path: string): string {
    return `'${path.replace(/'/g, `'\\''`)}'`
}

/** A step that runs these commands, each with the paths it is for, as root, who may do what VODLoft may not. */
function rootStep(what: string, commands: [string, string[]][], {container}: FileAccess): InstructionStep {
    const asRoot = container ? 'docker exec -u root vodloft' : 'sudo'
    const command = commands.filter(([, paths]) => paths.length > 0)
        .map(([run, paths]) => `${asRoot} ${run} -- ${paths.map(quoted).join(' ')}`).join(' && ')
    return container ? {
        text: `${what} Run this on the computer Docker runs on. If you gave the container another name than vodloft, use that name:`,
        command,
    } : {
        text: `${what} Run this on the computer VODLoft runs on:`,
        command,
    }
}

const REFUSED_TOO = 'Does the command say "Operation not permitted", "Permission denied" or "Read-only file system"? Then the '
    + 'files are on a NAS or disk that does not allow it.'

/** The steps that let VODLoft change exactly these files. */
export function accessSteps(access: FileAccess): InstructionStep[] {
    const steps = [rootStep('Give the files to the user VODLoft runs as.', [
        [`chown ${access.user}`, access.paths], [`chown -R ${access.user}`, access.bundles],
    ], access)]
    if (access.container && access.owner) {
        const [puid, pgid] = access.owner.split(':')
        steps.push({
            text: 'Do other programs need the files to keep their owner? Then skip step 1 and let VODLoft run as that '
                + 'owner. Run this in the folder of your docker-compose.yml. If that file has numbers of its own for '
                + `PUID and PGID, change them there to ${puid} and ${pgid} instead:`,
            command: `printf '\\nPUID=${puid}\\nPGID=${pgid}\\n' >> .env && docker compose up -d`,
        })
    }
    return [
        ...steps,
        {
            text: `${REFUSED_TOO} In the settings of the NAS, let the user VODLoft connects as read and write in the shared `
                + 'folder, with everything in it. If the folder is mounted read-only (:ro), change that.',
        },
        {text: 'Try again what VODLoft could not do.'},
    ]
}

/** The steps to delete exactly these files without VODLoft, for someone who wanted them gone anyway. ``onDelete`` does
 *  again in VODLoft what was refused; without it, the user is told to. */
export function deleteSteps(access: FileAccess, onDelete?: () => Promise<unknown>): InstructionStep[] {
    return [
        rootStep(`Delete ${access.paths.length + access.bundles.length === 1 ? 'the file' : 'the files'} yourself.`, [
            [access.bundles.length > 0 ? 'rm -r' : 'rm', [...access.paths, ...access.bundles]],
        ], access),
        {text: `${REFUSED_TOO} Delete them there instead, such as in the file manager of the NAS.`},
        {
            text: `${onDelete ? 'Then press Delete here' : 'Then delete again in VODLoft'}, so VODLoft removes the download too. `
                + 'Otherwise it sees a missing file, which it may download again.',
            action: onDelete && {label: 'Delete', className: 'btn btn-danger', run: onDelete},
        },
    ]
}
