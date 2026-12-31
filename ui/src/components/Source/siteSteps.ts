import type {InstructionStep} from '../common/Instructions'

/** The steps a Site gives for getting what it asks for, as instructions. */
export function siteSteps(steps: {text: string, url: string | null, button: string | null}[]): InstructionStep[] {
    return steps.map(({text, url, button}) => ({text, links: url ? [{label: button ?? 'Open', url}] : []}))
}
