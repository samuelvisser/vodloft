import type {ComponentType} from 'react'

import DailyWireSettingsTab from '../Settings/DailyWireSettingsTab'
import type {SettingsTabProps} from '../Settings/SettingsTabTypes'
import YouTubeApiSettings, {YouTubeApiKey} from './YouTubeApiSettings'

/** The screens a Source brings with it: its API key and its own settings. The API key shows on the Sites it is
 *  for, under Settings › Sites › Authentication. */
type SourceComponents = {
    ApiKey?: ComponentType
    /** The Source's own settings under Settings › Sites. Beside an ApiKey they are the key's settings, so they only
     *  show while a Site that takes the key is added. */
    Settings?: ComponentType<SettingsTabProps>
    /** What an API key makes better, for the note on Home that asks for one. */
    apiKeyBenefits?: string
}

const SOURCE_COMPONENTS: Record<string, SourceComponents> = {
    dailywire: {Settings: DailyWireSettingsTab},
    ytdlp: {
        ApiKey: YouTubeApiKey, Settings: YouTubeApiSettings,
        apiKeyBenefits: 'With a free YouTube Data API key, a channel of thousands of videos is listed in under a minute '
            + 'instead of hours, new videos are found sooner, searching YouTube is quicker, and the daily check notices '
            + 'removed and private videos.',
    },
}

export function sourceComponents(sourceId: string): SourceComponents {
    return SOURCE_COMPONENTS[sourceId] ?? {}
}
