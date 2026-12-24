import { useEffect, useRef, useState } from 'react'
import {useFileChangeRules} from '../../lib/fileChanges'
import {Link, useNavigate, useParams, useSearchParams} from 'react-router-dom'
import {Controller, useForm} from 'react-hook-form'
import {zodResolver} from '@hookform/resolvers/zod'
import CustomMetadataEditor from '../../components/CustomMetadataEditor/CustomMetadataEditor'
import { useQueryClient } from '@tanstack/react-query'
import {FontAwesomeIcon} from '@fortawesome/react-fontawesome'
import {useCollection, useCollectionSeasons} from '../../lib/queries'
import SimpleSelect from '../../components/common/SimpleSelect'
import {faIcon} from '../../icons/faIcon'
import OptionsEditor from '../../components/common/OptionsEditor/OptionsEditor'
import ReadMore from '../../utils/ReadMore'
import {hasSourceFeature, SourceFeature} from '../../types/schemas/source'
import CronEditor from '../../components/Settings/CronEditor'
import {useQuery} from '@tanstack/react-query'
import {toast} from '../../lib/toast'
import {getErrorMessageFromResponse} from '../../utils/helpers'
import {RefusedError} from '../../components/common/FileAccessInstructions'
import type {Refusal} from '../../types/schemas/file_access'
import EffectsPreview from '../../components/common/ChangePreview/EffectsPreview'
import ConfirmDialog from '../../components/ConfirmDialog/ConfirmDialog'
import SettingsMoveDialog from '../../components/ReconcileDialog/SettingsMoveDialog'
import {ChangePreviewSchema, type ChangePreview} from '../../types/schemas/change_preview'
import {removeEpisodePreviewFromStorage} from '../../lib/cache'
import {forgetDeletedCollection} from '../../lib/deletedCollection'
import {episodeQueryKeys} from '../../lib/collectionQueryOptions'
import {CheckFrequencyReg, CollectionTypeReg, CookiesModeReg, SplitChaptersReg, episodeIdentifierRegFor, musicIdentificationAdvice, EpisodeIdentifierValue, EpisodeOrderReg} from '../../types/collection'
import {CollectionUpdateFormSchema, type CollectionRead, type CollectionUpdateFormIn, type CollectionUpdateFormOut} from '../../types/schemas/collection'
import {getZodDefaults} from '../../utils/defaultZod'
import {buildServerAwareSubmit} from '../../utils/buildServerAwareSubmit'
import {capitalized} from '../../types/creator'
import ChangeIdentificationDialog from '../../components/ChangeIdentificationDialog/ChangeIdentificationDialog'
import ProgressSelect from '../../components/common/ProgressSelect'
import {frontendOperationDefinitions} from '../../lib/operationDefinitions'
import {apiUrl} from '../../lib/api'
import SeasonsDialog from '../../components/CollectionSeasons/SeasonsDialog'
import CollectionPictureField from '../../components/CollectionPicture/CollectionPictureField'
import PageHeader, {PageHeaderAction} from '../../components/common/PageHeader'
import {collectionWords, wordsFor} from '../../lib/collectionWords'
import {nameInText} from '../../lib/nameInText'
import Breadcrumb from '../../components/common/Breadcrumb/Breadcrumb'
import DialogSwitch from '../../components/common/DialogSwitch'
import DisabledReason from '../../components/common/DisabledReason'
import Locked, {LockedArea} from '../../components/common/Locked'
import {demoLock} from '../../lib/publicConfig'
import Switch from 'react-switch'
import {useAccess} from '../../lib/access'
import {useDocumentTitle} from '../../lib/useDocumentTitle'


type RouteParams = { id?: string }

/** The form's values for a collection as the server has it. */
function formValues(collection: CollectionRead): CollectionUpdateFormIn {
  return {
    sharingUrl: collection.sharingUrl ?? '',
    title: collection.title,
    authorName: collection.authorName,
    genre: collection.genre ?? '',
    contentRating: collection.contentRating ?? '',
    type: CollectionTypeReg.normalize(collection.type) ?? 'series',
    showSeasons: collection.showSeasons,
    episodeOrder: collection.episodeOrder,
    ytdlpOptions: collection.ytdlpOptions ?? '',
    checkFrequency: collection.checkFrequency,
    checkCron: collection.checkCron || getZodDefaults(CollectionUpdateFormSchema).checkCron,
    cookiesMode: collection.cookiesMode,
    splitChapters: collection.splitChapters,
  }
}

export default function EditCollectionPage() {
  const { id } = useParams<RouteParams>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [metadataOpen, setMetadataOpen] = useState(false)
  // The Move dialog, for the downloaded episodes a save of the seasons left in another season.
  const [searchParams, setSearchParams] = useSearchParams()
  // A message about new playlists opens the Seasons dialog straight away.
  const seasonsOpen = searchParams.get('seasons') === '1'
  const setSeasonsOpen = (next: boolean) => setSearchParams((params) => {
    const changed = new URLSearchParams(params)
    if (next) changed.set('seasons', '1')
    else changed.delete('seasons')
    return changed
  }, {replace: true})
  const [urlCopied, setUrlCopied] = useState(false)
  const [deleteConfirm, setDeleteConfirm] = useState(false)
  const [deleteFiles, setDeleteFiles] = useState(false)
  const [deleteError, setDeleteError] = useState<Refusal | null>(null)
  // Where VODLoft leaves downloaded files as they are, it offers to delete none with the collection.
  const downloadOnly = !useFileChangeRules().deletes
  const mayDeleteFiles = !!useAccess().access?.deleteFiles && !downloadOnly
  const {data: collection, isFetchedAfterMount} = useCollection(id)
  useDocumentTitle(collection ? `Edit ${collection.title}` : 'Edit collection')
  // A Music collection that is one album, such as one made from an album, has no albums to group its tracks by.
  const {data: seasons} = useCollectionSeasons(id)
  const oneSeason = seasons?.length === 1
  const form = useForm<CollectionUpdateFormIn, unknown, CollectionUpdateFormOut>({
    resolver: zodResolver(CollectionUpdateFormSchema),
    defaultValues: getZodDefaults(CollectionUpdateFormSchema),
    shouldFocusError: true,
  })
  const {register, control, reset, watch, formState: {errors, isSubmitting}} = form
  const values = watch()
  // The collection the form was filled from, and whether that was the server's copy rather than the browser's.
  const filledFrom = useRef<{id: string, fresh: boolean} | null>(null)

  // What the collection calls its seasons and episodes, by the type chosen here.
  const type = values.type ?? 'series'
  const words = wordsFor({type, site: collection?.site})
  // What the parts of a video split by its chapters are: sound in a Music collection, such as an album of tracks.
  const parts = collectionWords(type, 'audio')
  const musicParts = collectionWords('music', 'audio')

  // The page opens with the collection as the browser kept it, then takes the server's copy once that arrives, keeping
  // what the user already changed: saving the browser's copy could undo a change made elsewhere since.
  useEffect(() => {
    if (!id || !collection || collection.slug !== id) return
    const filled = filledFrom.current
    if (filled?.id === id && (filled.fresh || !isFetchedAfterMount)) return
    reset(formValues(collection), {keepDirtyValues: filled?.id === id})
    filledFrom.current = {id, fresh: isFetchedAfterMount}
  }, [id, collection, isFetchedAfterMount, reset])

  const [identificationTarget, setIdentificationTarget] = useState<EpisodeIdentifierValue | null>(null)

  const creator = collection?.creatorSlug && collection.creatorTitle && collection.creatorNames ? {
    slug: collection.creatorSlug, title: collection.creatorTitle, word: collection.creatorNames.singular,
  } : null
  const usesYtdlp = hasSourceFeature(collection, SourceFeature.YTDLP_OPTIONS)
  const optionalCookies = hasSourceFeature(collection, SourceFeature.OPTIONAL_COOKIES)
  const chapters = hasSourceFeature(collection, SourceFeature.CHAPTERS)
  // A collection that holds only what its links have may go without a link of its own, or change it.
  const linkOptional = collection?.outsideVideos === 'only'
  const {data: suggestion} = useQuery({
    queryKey: ['collection', id, 'checkSuggestion'],
    enabled: !!id,
    queryFn: async ({signal}) => {
      const r = await fetch(`${apiUrl()}/collections/${id}/check-suggestion`, {signal, credentials: 'include'})
      if (!r.ok) return null
      return ((await r.json()) as {suggestion: string | null}).suggestion
    },
  })
  // Why the seasons always show, when a setting of the collection makes them.
  const seasonsShownReason = collection?.seasonsShownBy ? {
    seasonal: `${words.season.Plural} always show, because the ${words.episode.plural} are identified by ${words.season.singular} and ${words.episode.singular}.`,
    outside_videos: `${words.season.Plural} always show, because the ${words.season.plural} bring in videos of their own that the collection's link doesn't have.`,
  }[collection.seasonsShownBy] : undefined
  const cookiesNeededUntil = collection?.cookiesNeededUntil ?? null
  const cookiesInUse = cookiesNeededUntil !== null && cookiesNeededUntil.getTime() > Date.now()

  const onCancel = () => navigate(`/collection/${id ?? ''}`)
  const buildPayload = (data: CollectionUpdateFormOut): Record<string, unknown> => {
    if (!collection) return {}
    return {
      title: data.title,
      description: collection.description,
      sharingUrl: data.sharingUrl || null,
      ...(collection.membershipLevel !== undefined ? {membershipLevel: collection.membershipLevel} : {}),
      authorName: data.authorName,
      authorHeadshotPath: collection.authorHeadshotPath ?? null,
      backgroundImagePath: collection.backgroundImagePath ?? null,
      logoImagePath: collection.logoImagePath ?? null,
      thumbnailLandscapePath: collection.thumbnailLandscapePath ?? null,
      thumbnailPortraitPath: collection.thumbnailPortraitPath ?? null,
      thumbnailSquarePath: collection.thumbnailSquarePath ?? null,
      ...(usesYtdlp ? {ytdlpOptions: data.ytdlpOptions} : {}),
      type: data.type,
      episodeOrder: data.episodeOrder,
      genre: data.genre,
      contentRating: data.contentRating,
      checkFrequency: data.checkFrequency,
      ...(data.checkFrequency === 'own' ? {checkCron: data.checkCron} : {}),
      ...(optionalCookies ? {cookiesMode: data.cookiesMode} : {}),
      ...(chapters ? {splitChapters: data.splitChapters} : {}),
      // A setting that shows the seasons anyway leaves the user's own choice as it was.
      ...(collection.seasonsShownBy ? {} : {showSeasons: data.showSeasons}),
    }
  }
  const patch = (payload: Record<string, unknown>) => fetch(`${apiUrl()}/collections/${id}`, {
    method: 'PATCH',
    headers: {'Content-Type': 'application/json'},
    credentials: 'include',
    body: JSON.stringify(payload),
  })
  const afterSave = async (moving: boolean) => {
    if (!id || !collection) return
    if (values.episodeOrder !== collection.episodeOrder) {
      // The stored preview and loaded pages are in the old order.
      removeEpisodePreviewFromStorage(id)
      qc.removeQueries({queryKey: episodeQueryKeys.forCollection(id)})
    }
    await Promise.all([
      qc.invalidateQueries({ queryKey: ['collection', id] }),
      qc.invalidateQueries({ queryKey: ['collections'] }),
      qc.invalidateQueries({ queryKey: ['collectionsView'] }),
    ])
    if (moving) toast.success('Collection saved, moving the downloads')
    navigate(`/collection/${id}`)
  }

  // The Move dialog of a save that moves downloaded files, such as after a new name: the settings, and what moves.
  const [moveReview, setMoveReview] = useState<{payload: Record<string, unknown>, preview: ChangePreview} | null>(null)
  const [moveSaving, setMoveSaving] = useState(false)
  const [moveError, setMoveError] = useState<string | null>(null)
  /** What saving ``payload`` moves; null when it moves nothing, or the preview fails and the save says why. */
  const reviewMoves = async (payload: Record<string, unknown>): Promise<ChangePreview | null> => {
    const r = await fetch(`${apiUrl()}/collections/${id}/preview`, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, credentials: 'include', body: JSON.stringify(payload),
    }).catch(() => null)
    if (!r?.ok) return null
    const preview = ChangePreviewSchema.parse(await r.json())
    return preview.effects.renamed.length > 0 ? preview : null
  }

  const onSave = buildServerAwareSubmit<CollectionUpdateFormIn, CollectionUpdateFormOut>(form, async (data) => {
    if (!id || !collection) return
    const payload = buildPayload(data)
    // A change that moves downloaded files asks first, in the Move dialog, which saves and moves them.
    const preview = await reviewMoves(payload)
    if (preview) {
      setMoveError(null)
      setMoveReview({payload, preview})
      return
    }
    return patch(payload)
  }, {
    genericMessage: 'The collection could not be saved',
    onSuccess: () => afterSave(false),
  })

  const onSaveAndMove = async () => {
    if (!moveReview) return
    setMoveSaving(true)
    setMoveError(null)
    try {
      const r = await patch({...moveReview.payload, fingerprint: moveReview.preview.fingerprint})
      if (r.ok) {
        setMoveReview(null)
        await afterSave(true)
        return
      }
      const body = await r.json().catch(() => null)
      if (r.status === 409) {
        // What moves changed since the dialog showed it: show it again, to save once more.
        const preview = await reviewMoves(moveReview.payload)
        setMoveReview(preview ? {payload: moveReview.payload, preview} : null)
        setMoveError(typeof body?.detail === 'string' ? body.detail : 'What saving moves changed. Check it again before you save.')
        return
      }
      const refusal = Array.isArray(body?.detail) ? body.detail[0]?.msg : body?.detail
      setMoveError(typeof refusal === 'string' ? refusal : `The collection could not be saved (HTTP ${r.status})`)
    } finally {
      setMoveSaving(false)
    }
  }

  const closeDeleteConfirm = () => { setDeleteConfirm(false); setDeleteFiles(false); setDeleteError(null) }
  const onConfirmDelete = async () => {
    if (!id) return
    const url = `${apiUrl()}/collections/${id}${mayDeleteFiles && deleteFiles ? '?deleteFiles=true' : ''}`
    const r = await fetch(url, { method: 'DELETE', credentials: 'include' })
    if (!r.ok) {
      const {error, access} = await getErrorMessageFromResponse(r)
      setDeleteError({error: `The collection was not deleted. ${error}`, access})
      return
    }
    closeDeleteConfirm()
    await forgetDeletedCollection(qc, id)
    navigate('/library?type=collections')
  }


  if (!id) {
    return (
      <section className="view" aria-labelledby="edit-collection-title">
        <div className="view-header">
          <h1 id="edit-collection-title">Edit collection</h1>
        </div>
        <p>Collection not found.</p>
        <div className="actions" style={{ marginTop: 12 }}>
          <Link className="btn" to="/">Back</Link>
        </div>
      </section>
    )
  }

  const onCopyUrl = async () => {
    if (!values.sharingUrl) return
    try {
      await navigator.clipboard.writeText(values.sharingUrl)
      setUrlCopied(true)
      setTimeout(() => setUrlCopied(false), 2000)
    } catch {
      // The URL stays visible in the field when clipboard access is unavailable.
    }
  }

  return (
    <section className="view" aria-labelledby="edit-collection-title">
      {collection && (
        <Breadcrumb className="page-breadcrumb" items={[
          {label: 'Library', to: '/library'},
          // A creator's collection often has the creator's name, so it says which of the two it is.
          {label: collection.creatorSlug ? `Collection ${collection.title}` : collection.title, to: `/collection/${collection.slug}`},
        ]}/>
      )}
      <PageHeader
        title="Edit collection" titleId="edit-collection-title"
        actions={collection && (
          <>
            <PageHeaderAction icon={faIcon('fass', 'layer-group')} label={words.season.Plural} variant="secondary" caption onClick={() => setSeasonsOpen(true)}/>
            <PageHeaderAction icon={faIcon('fass', 'list')} label="Metadata" variant="secondary" caption onClick={() => setMetadataOpen(true)}/>
          </>
        )}
      />

      <form className="form" onSubmit={onSave} noValidate>
        <div className="form-row">
          <label htmlFor="collection-url">Collection URL</label>
          <div className="rss-feed-url-group">
            <input
              id="collection-url"
              className="input rss-feed-url-input"
              type="url"
              inputMode="url"
              placeholder="https://…"
              {...register('sharingUrl')}
              disabled={!linkOptional}
              aria-invalid={errors.sharingUrl ? true : undefined}
              aria-describedby={linkOptional ? 'collection-url-help' : undefined}
            />
            <div className="rss-feed-url-actions">
              <button
                type="button"
                className="rss-feed-url-action"
                onClick={onCopyUrl}
                disabled={!values.sharingUrl}
                aria-label={urlCopied ? 'Collection URL copied' : 'Copy collection URL'}
                title={urlCopied ? 'Copied!' : 'Copy collection URL'}
                aria-live="polite"
              >
                <FontAwesomeIcon
                  className="rss-feed-url-action-icon"
                  icon={faIcon('fass', urlCopied ? 'check' : 'copy') as any}
                  aria-hidden="true"
                />
                <span className="rss-feed-url-action-text">{urlCopied ? 'Copied!' : 'Copy'}</span>
              </button>
            </div>
          </div>
          {errors.sharingUrl && <div className="error" role="alert">{errors.sharingUrl.message}</div>}
          {linkOptional && (
            <div className="help" id="collection-url-help">
              {collection?.kind === 'custom'
                ? 'Optional. A link of its own turns this custom collection into a channel or a list collection, by what the link is.'
                : `Optional. This collection holds only what its ${words.season.plural} have. A channel link here offers that channel's playlists in the ${words.season.Plural} window and finds new ones.`}
            </div>
          )}
        </div>

        <div className="form-row">
          <label htmlFor="collection-name">Collection name</label>
          <input
            id="collection-name"
            className="input"
            type="text"
            {...register('title')}
            aria-invalid={errors.title ? true : undefined}
            aria-describedby={errors.title ? 'collection-name-error' : undefined}
          />
          {errors.title && <div id="collection-name-error" className="error" role="alert">{errors.title.message}</div>}
        </div>

        <div className="form-row">
          <label htmlFor="collection-author">{creator ? capitalized(creator.word) : 'Author'}</label>
          {creator ? (
            // A creator's collection has its creator's name as its author.
            <input id="collection-author" className="input" type="text" value={creator.title} disabled aria-describedby="collection-author-help"/>
          ) : (
            <input
              id="collection-author"
              className="input"
              type="text"
              {...register('authorName')}
              aria-invalid={errors.authorName ? true : undefined}
              aria-describedby={errors.authorName ? 'collection-author-error' : undefined}
            />
          )}
          {errors.authorName && <div id="collection-author-error" className="error" role="alert">{errors.authorName.message}</div>}
          {creator && (
            <div className="help" id="collection-author-help">
              The name of its {creator.word}. Change it on the{' '}
              <Link to={`/edit-creator/${creator.slug}`}>{creator.word}'s Edit page</Link>.
            </div>
          )}
        </div>

        {/* A collection without a link of its own has no Site to give it a picture. */}
        {collection && !collection.sharingUrl && <CollectionPictureField collection={collection}/>}

        <div className="form-row">
          <label htmlFor="collection-genre">Genre</label>
          <input
            id="collection-genre"
            className="input"
            type="text"
            placeholder="Documentaries"
            {...register('genre')}
            aria-invalid={errors.genre ? true : undefined}
            aria-describedby="collection-genre-help"
          />
          {errors.genre && <div className="error" role="alert">{errors.genre.message}</div>}
          <div className="help" id="collection-genre-help">
            Written into the NFO files that a Local Media Profile saves, so Jellyfin, Emby and Kodi show it.
          </div>
        </div>

        <div className="form-row">
          <label htmlFor="collection-content-rating">Content rating</label>
          <input
            id="collection-content-rating"
            className="input"
            type="text"
            placeholder="TV-14"
            {...register('contentRating')}
            aria-invalid={errors.contentRating ? true : undefined}
            aria-describedby="collection-content-rating-help"
          />
          {errors.contentRating && <div className="error" role="alert">{errors.contentRating.message}</div>}
          <div className="help" id="collection-content-rating-help">
            The rating media servers show for the show and its {words.episode.plural}, such as TV-14 or TV-Y.
          </div>
        </div>

        <div className="form-row">
          <label htmlFor="collection-type">Collection type</label>
          <Controller name="type" control={control} render={({field}) => (
            <SimpleSelect
              inputId="collection-type"
              registry={CollectionTypeReg}
              value={field.value}
              onChange={field.onChange}
              aria-invalid={!!errors.type}
              aria-describedby={errors.type ? 'collection-type-error' : 'collection-type-help'}
            />
          )}/>
          {errors.type && <div id="collection-type-error" className="error" role="alert">{errors.type.message}</div>}
          <div className="help" id="collection-type-help">
            {CollectionTypeReg.getHelp(type) ? `${CollectionTypeReg.getHelp(type)}. ` : ''}The Local Media Profiles offered for this collection depend on
            its type: a Music collection takes profiles available for Music.
          </div>
        </div>

        <div className="form-row">
          <label htmlFor="collection-episode-identification">{words.episode.Singular} identification</label>
          <ProgressSelect
            inputId="collection-episode-identification"
            registry={episodeIdentifierRegFor(type)}
            value={collection?.episodeIdentifier ?? null}
            isDisabled={!collection}
            definition={frontendOperationDefinitions['collection.change_identification']}
            resourceId={collection?.id}
            targetValueKey="episode_identifier"
            activeLabel={`Renumbering ${words.episode.plural}`}
            busyReason={`VODLoft is still numbering the ${words.episode.plural} of ${collection?.title ?? 'this collection'} again and renaming their files. You can change the identification again once that is done.`}
            onChange={(value) => {
              if (collection && value !== collection.episodeIdentifier) {
                setIdentificationTarget(value as EpisodeIdentifierValue)
              }
            }}
            aria-describedby="collection-episode-identification-help"
          />
          <div className="help" id="collection-episode-identification-help">
            How VODLoft numbers the {words.episode.plural}. Changing it numbers every {words.episode.singular} again, renames the files
            that are named by their numbers and rewrites their metadata.
          </div>
          {musicIdentificationAdvice(type, collection?.episodeIdentifier, oneSeason) && (
            <div className="help form-advice" role="status">{musicIdentificationAdvice(type, collection?.episodeIdentifier, oneSeason)}</div>
          )}
        </div>

        <div className="form-row">
          <label htmlFor="collection-show-seasons">Show {words.season.plural}</label>
          <DisabledReason reason={seasonsShownReason} placement="below-start">
            {({describedBy, explain}) => (
              <span onClick={seasonsShownReason ? explain : undefined} aria-describedby={describedBy}>
                <Controller name="showSeasons" control={control} render={({field}) => (
                  <Switch
                    id="collection-show-seasons"
                    checked={seasonsShownReason ? true : !!field.value}
                    disabled={!!seasonsShownReason || !collection}
                    onChange={field.onChange}
                    onColor="#0ea5e9" offColor="#d1d5db" uncheckedIcon={false} checkedIcon={false}
                    aria-describedby="collection-show-seasons-help"
                  />
                )}/>
              </span>
            )}
          </DisabledReason>
          {errors.showSeasons && <div className="error" role="alert">{errors.showSeasons.message}</div>}
          <div className="help" id="collection-show-seasons-help">
            {seasonsShownReason || values.showSeasons
              ? `The Collection page shows one ${words.season.singular} at a time, with a choice of ${words.season.singular} above the ${words.episode.plural}, or all of them together.`
              : `The Collection page shows every ${words.episode.singular} together, each with the name of its ${words.season.singular}.`}
            {/* A collection with one season is that season: its page has no choice to show until it has more. */}
            {(seasonsShownReason || values.showSeasons) && oneSeason && (
              <>
                {` This Collection has one ${words.season.singular} for now, so its page has nothing to choose yet. `}
                <button type="button" className="read-more-toggle" onClick={() => setSeasonsOpen(true)}>
                  Edit {words.season.plural}
                </button>
              </>
            )}
          </div>
        </div>

        <div className="form-row">
          <label htmlFor="collection-episode-order">{words.episode.Singular} order</label>
          <Controller name="episodeOrder" control={control} render={({field}) => (
            <SimpleSelect inputId="collection-episode-order" registry={EpisodeOrderReg} value={field.value} onChange={field.onChange}
                          aria-invalid={!!errors.episodeOrder}/>
          )}/>
          {errors.episodeOrder && <div className="error" role="alert">{errors.episodeOrder.message}</div>}
          <div className="help">
            {collection?.episodeIdentifier === 'seasonal'
              ? `The order of the ${words.episode.plural} within each ${words.season.singular}`
              : `The order of the ${words.episode.plural}`}
            {' '}on the Collection page and in podcast apps that follow its RSS feeds.
            By default a seasonal Collection starts each {words.season.singular} at its first {words.episode.singular}, and any other Collection lists its newest {words.episode.singular} first.
          </div>
        </div>

        {usesYtdlp && (
          <div className="form-row">
            <label htmlFor="collection-ytdlp-options">Your own yt-dlp options</label>
            <Locked reason={demoLock('ytdlp')}>
            <Controller name="ytdlpOptions" control={control} render={({field}) => (
              <OptionsEditor
                id="collection-ytdlp-options"
                value={field.value ?? ''}
                onChange={field.onChange}
                onBlur={field.onBlur}
                invalid={!!errors.ytdlpOptions}
                describedBy={errors.ytdlpOptions ? 'collection-ytdlp-options-errors' : 'collection-ytdlp-options-help'}
              />
            )}/>
            </Locked>
            {errors.ytdlpOptions && (
              <div id="collection-ytdlp-options-errors" className="error" role="alert" aria-live="polite">{errors.ytdlpOptions.message}</div>
            )}
            <div className="help" id="collection-ytdlp-options-help">
              <ReadMore summary="Exceptions for this Collection, on top of the yt-dlp Source’s options in Settings. Most Collections leave this empty.">
                <p>These lines come after the yt-dlp options in Settings, under Sources{collection?.creatorSlug ? <>, and after those of <Link to={`/edit-creator/${collection.creatorSlug}`}>{collection.creatorTitle ?? 'its creator'}</Link></> : null}, so for an option set in more than one place this Collection’s wins.
                  Each line is checked with yt-dlp’s own parser, and the same options are blocked as in Settings.</p>
              </ReadMore>
            </div>
          </div>
        )}

        <div className="form-row">
          <label htmlFor="collection-check-frequency">Look for new {words.episode.plural}</label>
          <Locked reason={demoLock('schedules')}>
            <Controller name="checkFrequency" control={control} render={({field}) => (
              <SimpleSelect inputId="collection-check-frequency" registry={CheckFrequencyReg} value={field.value} onChange={field.onChange}
                            aria-invalid={!!errors.checkFrequency}/>
            )}/>
          </Locked>
          {errors.checkFrequency && <div className="error" role="alert">{errors.checkFrequency.message}</div>}
          <div className="help">
            {values.checkFrequency === 'less_often'
              ? 'At most every six hours, for a Collection that rarely posts. It still saves checks for everything else.'
              : values.checkFrequency === 'own'
                ? 'Only on the schedule below; the regular checks leave this Collection alone.'
                : 'On the schedule in Settings, like other Collections.'}
            {suggestion ? <> {suggestion}</> : null}
          </div>
        </div>

        {values.checkFrequency === 'own' && (
          <div className="form-row">
            <Controller name="checkCron" control={control} render={({field}) => (
              <LockedArea reason={demoLock('schedules')}>
                <CronEditor
                  id="collection-check-cron"
                  label="Check schedule"
                  value={field.value ?? ''}
                  error={errors.checkCron?.message}
                  onChange={field.onChange}
                />
              </LockedArea>
            )}/>
          </div>
        )}

        {chapters && (
          <div className="form-row">
            <label htmlFor="collection-split-chapters">Videos with chapters</label>
            <Controller name="splitChapters" control={control} render={({field}) => (
              <SimpleSelect inputId="collection-split-chapters" registry={SplitChaptersReg} value={field.value ? 'split' : 'whole'}
                            onChange={(value) => field.onChange(value === 'split')} aria-invalid={!!errors.splitChapters}/>
            )}/>
            {errors.splitChapters && <div className="error" role="alert">{errors.splitChapters.message}</div>}
            <div className="help">
              <ReadMore summary={
                values.splitChapters
                  ? `Each new video with chapters becomes ${parts.season.a} of its own, named after the video, with ${parts.episode.a} per chapter.`
                  : `Each video is one ${words.episode.singular}, chapters and all.`
              }>
                <p>Splitting suits full albums uploaded as one video: in a Music Collection each video becomes {musicParts.season.a} and
                  each chapter {musicParts.episode.a}. Each part downloads only its own stretch of the video and has its own file, so a
                  podcast app or music player plays it like any other {parts.episode.singular}. A feed can't stream a part straight from
                  the site, because the site only has the whole video.</p>
                <p>This only changes videos found from now on. Videos already in the Collection stay as they are.</p>
              </ReadMore>
            </div>
          </div>
        )}

        {optionalCookies && (
          <div className="form-row">
            <label htmlFor="collection-cookies-mode">Use the cookies file</label>
            <Controller name="cookiesMode" control={control} render={({field}) => (
              <SimpleSelect inputId="collection-cookies-mode" registry={CookiesModeReg} value={field.value} onChange={field.onChange}
                            aria-invalid={!!errors.cookiesMode}/>
            )}/>
            {errors.cookiesMode && <div className="error" role="alert">{errors.cookiesMode.message}</div>}
            <div className="help">
              <ReadMore summary={
                values.cookiesMode === 'automatic'
                  ? (cookiesInUse
                    ? `A download needed signing in, so downloads use the cookies file until ${cookiesNeededUntil!.toLocaleDateString()}.`
                    : 'Downloads run without the cookies file until one fails because the site wants you signed in.')
                  : values.cookiesMode === 'always'
                    ? 'Every download of this Collection signs in with the cookies file.'
                    : 'Downloads of this Collection never sign in, even when that makes them fail.'
              }>
                <p>The cookies file is added per site in Settings, under Sources › Authentication. Signing in for every download can get an account
                  flagged, so by default VODLoft only uses it after a download failed because the site asked for a
                  sign-in, such as a bot check or a members-only video. It then keeps using it for a week, starting with
                  the retry.</p>
              </ReadMore>
            </div>
          </div>
        )}

        {errors.root && <div className="form-error-card" role="alert">{errors.root.message}</div>}

        <div className="actions">
          <button
            type="button"
            className="btn btn-danger"
            style={{marginRight: 'auto'}}
            onClick={() => setDeleteConfirm(true)}
            disabled={!collection}
          >
            <FontAwesomeIcon icon={faIcon('fass', 'trash')} aria-hidden="true"/>
            <span>Delete collection</span>
          </button>
          <button type="button" className="btn" onClick={onCancel}>Cancel</button>
          {/* Saving waits for the server's copy of the collection, so it never saves what the browser kept of it. */}
          <button type="submit" className="btn btn-primary" disabled={!collection || !isFetchedAfterMount || isSubmitting}>Save changes</button>
        </div>
      </form>

      {collection && (
        <ChangeIdentificationDialog
          open={identificationTarget !== null}
          collectionSlug={collection.slug}
          collectionTitle={collection.title}
          current={collection.episodeIdentifier as EpisodeIdentifierValue}
          collectionType={type}
          target={identificationTarget}
          episodeOrder={collection.episodeOrder}
          words={wordsFor(collection)}
          onDismiss={() => setIdentificationTarget(null)}
          onStarted={() => {
            setIdentificationTarget(null)
            navigate(`/collection/${collection.slug}`)
          }}
        />
      )}

      {collection && (
        <SettingsMoveDialog
          open={moveReview !== null}
          what={`the ${collectionWords(type).episode.plural} of ${nameInText(collection.title)}`}
          collectionSlug={collection.slug}
          words={collectionWords(type)}
          preview={moveReview?.preview ?? null}
          saving={moveSaving}
          error={moveError}
          onSave={onSaveAndMove}
          onDismiss={() => { if (!moveSaving) setMoveReview(null) }}
        />
      )}

      <SeasonsDialog
        open={seasonsOpen && !!collection}
        collectionSlug={id}
        collectionTitle={collection?.title ?? id}
        onDismiss={() => setSeasonsOpen(false)}
        // The dialog calls VODLoft's own seasons seasons, or what the collection's type calls them, never what its
        // Site calls them, such as playlists, which are the creator's lists there.
        words={wordsFor({type: collection?.type, site: collection?.site})}
      />


      <CustomMetadataEditor
        open={metadataOpen}
        title="Collection metadata"
        scope="collection"
        metadata={collection?.customMetadata ?? {}}
        endpoint={`/collections/${encodeURIComponent(id)}/metadata`}
        moves={collection ? {
          what: `the ${collectionWords(type).episode.plural} of ${nameInText(collection.title)}`,
          words: collectionWords(type),
          collectionSlug: collection.slug,
        } : undefined}
        invalidateQueryKeys={[
          ['collection', id],
          ['collections'],
          ['collectionsView'],
        ]}
        onDismiss={() => setMetadataOpen(false)}
      />

      <ConfirmDialog
        open={deleteConfirm}
        title="Delete collection"
        onDismiss={closeDeleteConfirm}
        icon={faIcon('fass', 'trash')}
        iconTone="danger"
        confirmButton={{
          label: 'Delete',
          onClick: onConfirmDelete,
          className: 'btn btn-danger',
        }}
      >
        <p>Are you sure you want to delete "{collection?.title ?? id}"? This action cannot be undone.</p>
        {mayDeleteFiles && (
          <DialogSwitch
            checked={deleteFiles} onChange={on => { setDeleteFiles(on); setDeleteError(null) }}
            label="Delete all downloaded media for this collection"
            help={deleteFiles
              ? 'Its downloaded files, and the files VODLoft saved beside them, are deleted from disk.'
              : 'Off, the downloaded files stay on disk.'}
          />
        )}
        {downloadOnly && (
          <p className="help">Its downloaded files stay on disk, as VODLoft only downloads new files.</p>
        )}
        <EffectsPreview
          path={`/collections/${encodeURIComponent(id)}/delete-downloads/preview`}
          draft={deleteConfirm && mayDeleteFiles && deleteFiles ? JSON.stringify({localMediaProfileId: null}) : null}
          nothing="It has no downloaded files."
          failure="VODLoft could not look up its downloaded files."
        />
        {deleteError && <RefusedError {...deleteError} onDelete={onConfirmDelete}/>}
      </ConfirmDialog>
    </section>
  )
}
