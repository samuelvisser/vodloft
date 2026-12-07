/**
 * Which Sites something may use: a switch per Site, and one for every other Site. A user limited to some Sites and the
 * Quick download rules in Settings both work this way. A Site without a switch of its own, such as one added later,
 * follows ``otherSites``.
 */
import {z} from 'zod'

export const SiteRulesSchema = z.object({
    sites: z.record(z.string(), z.boolean()),
    otherSites: z.boolean(),
})
export type SiteRules = z.infer<typeof SiteRulesSchema>

export function siteAllowed(rules: SiteRules, siteKey: string): boolean {
    return rules.sites[siteKey] ?? rules.otherSites
}

/** The rules with every shown Site's switch stored as it is shown, so changing one switch leaves the others alone. */
function settled(rules: SiteRules, shown: readonly string[]): Record<string, boolean> {
    return {...rules.sites, ...Object.fromEntries(shown.map((key) => [key, siteAllowed(rules, key)]))}
}

/** Switch one of the shown Sites on or off. */
export function withSite(rules: SiteRules, shown: readonly string[], siteKey: string, allowed: boolean): SiteRules {
    return {sites: {...settled(rules, shown), [siteKey]: allowed}, otherSites: rules.otherSites}
}

/** Switch the other Sites on or off; the shown Sites keep their own switches. */
export function withOtherSites(rules: SiteRules, shown: readonly string[], otherSites: boolean): SiteRules {
    return {sites: settled(rules, shown), otherSites}
}
