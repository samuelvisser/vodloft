import {useEffect} from 'react'

const APP_NAME = 'VODLoft'

/** Names the browser tab after what the page shows, such as "Lex Fridman Podcast · VODLoft". Until the page knows
 * its name, such as while a collection loads, the tab says VODLoft. */
export function useDocumentTitle(title: string | null | undefined) {
    useEffect(() => {
        document.title = title ? `${title} · ${APP_NAME}` : APP_NAME
        return () => { document.title = APP_NAME }
    }, [title])
}
