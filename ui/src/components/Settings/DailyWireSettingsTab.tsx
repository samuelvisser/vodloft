import type {SettingsTabProps} from './SettingsTabTypes'
import {DurationField, NumberField, SettingsDisclosure, TextField} from './SettingsControls'
import ReadMore from '../../utils/ReadMore'

/** Daily Wire's own settings, shown on its card in Settings › Sites. */
export default function DailyWireSettingsTab({draft, updateDraft, environmentVariableFor, errorFor}: SettingsTabProps) {
    return (
        <>
            <SettingsDisclosure
                title="Daily Wire API endpoints"
                description="Normally only change these for development, proxies or a Daily Wire API migration."
            >
                <TextField
                    id="settings-dw-middleware-api"
                    label="Middleware API"
                    value={draft.dwApi.middlewareApi}
                    error={errorFor('dwApi.middlewareApi')}
                    environmentVariable={environmentVariableFor('dwApi.middlewareApi')}
                    onChange={(value) => updateDraft((next) => {
                        next.dwApi.middlewareApi = value
                    })}
                    wide
                />
                <TextField
                    id="settings-dw-stream-api"
                    label="Stream API"
                    value={draft.dwApi.streamApi}
                    error={errorFor('dwApi.streamApi')}
                    environmentVariable={environmentVariableFor('dwApi.streamApi')}
                    onChange={(value) => updateDraft((next) => {
                        next.dwApi.streamApi = value
                    })}
                    wide
                />
            </SettingsDisclosure>

            <SettingsDisclosure
                title="OAuth client"
                description="Device-login identity and requested authorization scope."
            >
                <TextField
                    id="settings-oauth-issuer"
                    label="Issuer"
                    value={draft.dwOauth.issuer}
                    error={errorFor('dwOauth.issuer')}
                    environmentVariable={environmentVariableFor('dwOauth.issuer')}
                    onChange={(value) => updateDraft((next) => {
                        next.dwOauth.issuer = value
                    })}
                    wide
                />
                <TextField
                    id="settings-oauth-audience"
                    label="Audience"
                    value={draft.dwOauth.audience}
                    error={errorFor('dwOauth.audience')}
                    environmentVariable={environmentVariableFor('dwOauth.audience')}
                    onChange={(value) => updateDraft((next) => {
                        next.dwOauth.audience = value
                    })}
                    wide
                />
                <TextField
                    id="settings-oauth-client-id"
                    label="Client ID"
                    value={draft.dwOauth.clientId}
                    error={errorFor('dwOauth.clientId')}
                    environmentVariable={environmentVariableFor('dwOauth.clientId')}
                    onChange={(value) => updateDraft((next) => {
                        next.dwOauth.clientId = value
                    })}
                    wide
                />
                <TextField
                    id="settings-oauth-scope"
                    label="Scope"
                    value={draft.dwOauth.scope}
                    error={errorFor('dwOauth.scope')}
                    environmentVariable={environmentVariableFor('dwOauth.scope')}
                    onChange={(value) => updateDraft((next) => {
                        next.dwOauth.scope = value
                    })}
                    wide
                />
            </SettingsDisclosure>

            <SettingsDisclosure
                title="Request pacing"
                description="Rate-control thresholds used when VODLoft talks to The Daily Wire."
            >
                <DurationField
                    id="settings-fast-request-delay"
                    label="Minimum fast-request delay"
                    value={draft.dwTimeout.minFastRequestMs}
                    backendUnit="milliseconds"
                    error={errorFor('dwTimeout.minFastRequestMs')}
                    environmentVariable={environmentVariableFor('dwTimeout.minFastRequestMs')}
                    onChange={(value) => updateDraft((next) => {
                        next.dwTimeout.minFastRequestMs = value
                    })}
                />
                <NumberField
                    id="settings-max-fast-requests"
                    label="Fast requests before slowdown"
                    value={draft.dwTimeout.maxFastRequests}
                    min={1}
                    error={errorFor('dwTimeout.maxFastRequests')}
                    environmentVariable={environmentVariableFor('dwTimeout.maxFastRequests')}
                    onChange={(value) => updateDraft((next) => {
                        next.dwTimeout.maxFastRequests = value
                    })}
                />
                <DurationField
                    id="settings-slow-request-delay"
                    label="Minimum slow-request delay"
                    value={draft.dwTimeout.minSlowRequestMs}
                    backendUnit="milliseconds"
                    error={errorFor('dwTimeout.minSlowRequestMs')}
                    environmentVariable={environmentVariableFor('dwTimeout.minSlowRequestMs')}
                    onChange={(value) => updateDraft((next) => {
                        next.dwTimeout.minSlowRequestMs = value
                    })}
                />
            </SettingsDisclosure>

            <SettingsDisclosure
                title="Episode lifecycle timing"
                description="Fallback and cleanup thresholds used while an episode's state at The Daily Wire is settling."
            >
                <DurationField
                    id="settings-published-final"
                    label="Final publication threshold"
                    value={draft.episodeStatusTiming.publishedFinalAfterMinutes}
                    backendUnit="minutes"
                    error={errorFor('episodeStatusTiming.publishedFinalAfterMinutes')}
                    environmentVariable={environmentVariableFor('episodeStatusTiming.publishedFinalAfterMinutes')}
                    onChange={(value) => updateDraft((next) => {
                        next.episodeStatusTiming.publishedFinalAfterMinutes = value
                    })}
                    help={
                        <ReadMore summary={<span>Set to published final if still at published with countdown after this duration.</span>}>
                            <p>
                                Usually, VODLoft can determine an episode's status accurately. However, sometimes it might get stuck in <code>published
                                with countdown</code>.
                                If your download profiles are setup to only download <code>published final</code> episodes, this means they still skip
                                it. This setting acts
                                as a safety net to ensure <code>published with countdown</code> episodes eventually will always be considered <code>published
                                final</code>,
                                even if the conventional method of detecting this change failed.
                            </p>
                            <p>
                                This duration is measured starting from the time the episode was published.
                            </p>
                        </ReadMore>
                    }
                />
                <DurationField
                    id="settings-dw-processing-max"
                    label="Processing safeguard"
                    value={draft.episodeStatusTiming.dwProcessingMaxMinutes}
                    backendUnit="minutes"
                    error={errorFor('episodeStatusTiming.dwProcessingMaxMinutes')}
                    environmentVariable={environmentVariableFor('episodeStatusTiming.dwProcessingMaxMinutes')}
                    onChange={(value) => updateDraft((next) => {
                        next.episodeStatusTiming.dwProcessingMaxMinutes = value
                    })}
                    help={
                        <ReadMore summary={<span>Treat an episode still processing at The Daily Wire after this duration as removed from it.</span>}>
                            <p>
                                Usually, VODLoft can determine an episode's status accurately. However, sometimes an episode might get stuck
                                in <code>Processing at the source</code> at The Daily Wire. Once this duration passed, VODLoft treats it like an episode The
                                Daily Wire no longer has: without files it is deleted after a few more hours, with files it is marked Removed.
                            </p>
                            <p>
                                This duration is measured starting from the time the episode was published.
                            </p>
                        </ReadMore>
                    }
                />
            </SettingsDisclosure>
        </>
    )
}
