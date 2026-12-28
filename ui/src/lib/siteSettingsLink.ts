/** Where a Site's sign-in, cookies and API key are set: its row under Settings › Sites › Authentication, opened and
 *  scrolled to. */
export function siteSettingsLink(siteKey: string): string {
    return `/settings?${new URLSearchParams({tab: 'sources', site: siteKey}).toString()}`
}
