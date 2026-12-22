import type {InstructionStep, StepChoice} from '../components/common/Instructions'
import type {FileAccess} from '../types/schemas/file_access'

/** A path as one word of a shell command, whatever is in its name. */
function quoted(path: string): string {
    return `'${path.replace(/'/g, `'\\''`)}'`
}

/** Commands that each run once the one before it worked, one per line. They stay one input for the terminal, so a
 *  password `sudo` asks for is not answered with the next pasted line. */
function inTurn(...commands: string[]): string {
    return commands.join(' &&\n')
}

/** Paths as the end of a command: beside it when there is one, else each on a line of its own. */
function pathList(paths: string[]): string {
    return paths.length === 1 ? quoted(paths[0]) : paths.map((path) => `\\\n  ${quoted(path)}`).join(' ')
}

/** A step that runs these commands, each with the paths it is for, as root, who may do what VODLoft may not. */
function rootStep(commands: [string, string[]][], {container}: FileAccess) {
    const asRoot = container ? 'docker exec -u root vodloft' : 'sudo'
    return {
        text: container
            ? 'Run this on the computer Docker runs on. If you gave the container another name than vodloft, use that name:'
            : 'Run this on the computer VODLoft runs on:',
        command: inTurn(...commands.filter(([, paths]) => paths.length > 0)
            .map(([run, paths]) => `${asRoot} ${run} -- ${pathList(paths)}`)),
    }
}

/** The way to give VODLoft access while the files keep their owner: in a container it can run as that owner, and
 *  elsewhere, where it has a user of its own, it can join their group. */
function keepOwner(access: FileAccess): StepChoice | null {
    const when = 'If other programs need the files to keep their owner.'
    if (access.container && access.owner) {
        const [puid, pgid] = access.owner.split(':')
        return {
            label: 'Run VODLoft as their owner', when,
            text: 'Run this in the folder of your docker-compose.yml. If that file has numbers of its own for PUID and '
                + `PGID, change them there to ${puid} and ${pgid} instead:`,
            command: inTurn(`printf '\\nPUID=${puid}\\nPGID=${pgid}\\n' >> .env`, 'docker compose up -d'),
        }
    }
    if (access.group) {
        const {name, user} = access.group
        const {text, command} = rootStep([['chmod g+rwX', access.paths], ['chmod -R g+rwX', access.bundles]], access)
        return {
            label: 'Add VODLoft to their group', when,
            text: `This lets everyone in the group ${name} change the files, adds VODLoft to it and restarts VODLoft. ${text}`,
            command: inTurn(`sudo usermod -aG ${quoted(name)} ${quoted(user)}`, command, 'sudo systemctl restart vodloft'),
        }
    }
    return null
}

const REFUSED_TOO = 'Does the command say "Operation not permitted", "Permission denied" or "Read-only file system"? Then the '
    + 'files are on a NAS or disk that does not allow it.'

/** The steps that let VODLoft change exactly these files. */
export function accessSteps(access: FileAccess): InstructionStep[] {
    const giveFiles = rootStep([
        [`chown ${access.user}`, access.paths], [`chown -R ${access.user}`, access.bundles],
    ], access)
    const otherWay = keepOwner(access)
    return [
        otherWay ? {
            text: 'Pick the way that fits you:',
            choices: [
                {label: 'Give the files to VODLoft', when: 'Right for most people.', ...giveFiles},
                otherWay,
            ],
        } : {...giveFiles, text: `Give the files to the user VODLoft runs as. ${giveFiles.text}`},
        {
            text: `${REFUSED_TOO} In the settings of the NAS, let the user VODLoft connects as read and write in the shared `
                + `folder, with everything in it. If the folder is mounted read-only${access.container ? ' (:ro)' : ''}, change that.`,
        },
        {text: 'Try again what VODLoft could not do.'},
    ]
}

/** The steps to delete exactly these files without VODLoft, for someone who wanted them gone anyway. ``onDelete`` does
 *  again in VODLoft what was refused; without it, the user is told to. */
export function deleteSteps(access: FileAccess, onDelete?: () => Promise<unknown>): InstructionStep[] {
    const paths = [...access.paths, ...access.bundles]
    const remove = rootStep([[access.bundles.length > 0 ? 'rm -r' : 'rm', paths]], access)
    const steps: InstructionStep[] = [
        {...remove, text: `Delete ${paths.length === 1 ? 'the file' : 'the files'} yourself. ${remove.text}`},
        {text: `${REFUSED_TOO} Delete them there instead, such as in the file manager of the NAS.`},
    ]
    if (access.then) return [...steps, {text: access.then}]
    // Files that no longer belong to a download leave nothing to do in VODLoft.
    if (access.deletes?.length === 0) return steps
    return [
        ...steps,
        {
            text: `${onDelete ? 'Then press Delete here' : 'Then delete again in VODLoft'}, so VODLoft removes the download too. `
                + 'Otherwise it sees a missing file, which it may download again.',
            action: onDelete && {label: 'Delete', className: 'btn btn-danger', run: onDelete},
        },
    ]
}
