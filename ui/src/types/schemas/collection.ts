import {z} from "zod";
import {EpisodeIdentifierReg, EpisodeOrderReg, CollectionTypeReg} from "../collection";
import {ApiDateTimeSchema} from "./datetime";
import {NamesSchema, SiteReadSchema, SourcedFields} from "./source";
import {OutsideVideosValues} from "./collection_seasons";
import {DownloadProfileChangeSchema, IdentificationChangeSchema, ProfileFilesChangeSchema} from "./change_preview";


/** Ensure https:// if a scheme is missing */
function ensureProtocol(input: string): string {
    let v = (input ?? "").trim();
    if (!v) return v;
    if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(v)) v = "https://" + v;
    return v;
}

/** A collection's link. The Source that recognises it checks it and gives its canonical link. */
const collectionUrl = z
    .string()
    .nonempty({message: "URL is required"})
    .default('')
    .transform(ensureProtocol)
    .refine((s) => {
        try {
            return ["http:", "https:"].includes(new URL(s).protocol);
        } catch {
            return false;
        }
    }, {message: "Enter a valid link"});

/* ------------------------------------------------------------------ */
/* FORM schemas (only user-editable fields)                          */
/* ------------------------------------------------------------------ */
const CollectionBaseFormSchema = z.object({
    url: collectionUrl,
    /** The membership level the collection lists with, of those its Source offers; FREE at a Source without them. */
    membershipLevel: z.string().min(1, 'Pick a membership level').default('FREE'),
    type: z.union([z.enum(CollectionTypeReg.values), z.literal('')]).default('').pipe(z.enum(CollectionTypeReg.values)),
    episodeIdentifier: z.union([z.enum(EpisodeIdentifierReg.values), z.literal('')]).default('').pipe(z.enum(EpisodeIdentifierReg.values)),
});

export const CollectionCreateFormSchema = CollectionBaseFormSchema
export type CollectionCreateFormIn = z.input<typeof CollectionCreateFormSchema>;
export type CollectionCreateFormOut = z.output<typeof CollectionCreateFormSchema>;


export const CollectionUpdateFormSchema = CollectionBaseFormSchema
export type CollectionUpdateFormIn = z.input<typeof CollectionUpdateFormSchema>;
export type CollectionUpdateFormOut = z.output<typeof CollectionUpdateFormSchema>;


/* ------------------------------------------------------------------ */
/* PAYLOAD schema (what we POST to the backend)                    */
/* ------------------------------------------------------------------ */
const CollectionBasePayloadSchema = CollectionBaseFormSchema.extend({
    sourceKey: z.string().min(1, "sourceKey missing"),
    slug: z.string().min(1, "slug missing").default(''),
    title: z.string().min(1, "title missing").default(''),
    description: z.string().nullable(),
    backgroundImagePath: z.string().nullable(),
    logoImagePath: z.string().nullable(),
    sharingUrl: z.string(),

    authorName: z.string().min(1, "authorName missing").default(''),
    authorSlug: z.string().min(1, "authorSlug missing").default(''),
    authorHeadshotPath: z.string().nullable(),

    thumbnailLandscapePath: z.string().nullable(),
    thumbnailPortraitPath: z.string().nullable(),
    thumbnailSquarePath: z.string().nullable(),
})


export const CollectionCreatePayloadSchema = CollectionBasePayloadSchema.extend({
    /** Which of its Site's types of list the link is, as looking it up told. */
    listType: z.string().nullable().default(null),
})
export type CollectionCreatePayloadIn = z.input<typeof CollectionCreatePayloadSchema>;
export type CollectionCreatePayloadOut = z.output<typeof CollectionCreatePayloadSchema>;


export const CollectionUpdatePayloadSchema = CollectionBasePayloadSchema
export type CollectionUpdatePayloadIn = z.input<typeof CollectionUpdatePayloadSchema>;
export type CollectionUpdatePayloadOut = z.output<typeof CollectionUpdatePayloadSchema>;


/* ------------------------------------------------------------------ */
/* READ schema (lenient response)                                   */
/* ------------------------------------------------------------------ */
export const CollectionReadSchema = z.looseObject({
    id: z.int(),
    uuid: z.string(),
    slug: z.string(),
    ...SourcedFields,
    membershipLevel: z.string().nullable(),
    type: z.union([z.enum(CollectionTypeReg.values), z.string()]),
    episodeIdentifier: z.union([z.enum(EpisodeIdentifierReg.values), z.string()]),
    episodeOrder: z.enum(EpisodeOrderReg.values),
    authorSlug: z.string(),
    title: z.string(),
    description: z.string().nullable(),
    /** Null for a collection that holds only what its playlists have and has no link of its own. */
    sharingUrl: z.string().nullable(),
    /** 'only' when the collection holds only what its link seasons have, so its own link is optional. */
    outsideVideos: z.enum(OutsideVideosValues).optional(),
    /** What its own link is: a channel, which takes the channel's lists and can be in a creator, one list, or none, for a
     *  custom collection. */
    kind: z.enum(['channel', 'list', 'custom']).nullable().default(null),
    /** The website it is on; null for an older collection until VODLoft has found it. */
    site: SiteReadSchema.nullable().optional(),
    /** What the collection calls the creator behind it, such as host, or artist in a Music collection. Optional only
     *  for collections kept in the browser by an older VODLoft. */
    creatorNames: NamesSchema.optional(),
    /** Whether it can be in a creator: a channel or a list on a Site with creators, or a collection without a link of
     *  its own, which joins a creator in the Library by hand. */
    canJoinCreator: z.boolean().optional().default(false),
    /** What its Site calls its seasons, such as playlists in a YouTube channel collection; null where its type's word stands. */
    seasonNames: NamesSchema.nullable().optional(),
    /** What it is on its Site, in the Site's words, such as "YouTube channel" or "YouTube playlist", as a creator is
     *  named; null for a collection of links of its own. */
    kindName: z.string().nullable().optional(),
    backgroundImagePath: z.string().nullable().optional(),
    logoImagePath: z.string().nullable().optional(),

    authorName: z.string(),
    authorHeadshotPath: z.string().nullable().optional(),

    thumbnailLandscapePath: z.string().nullable().optional(),
    thumbnailPortraitPath: z.string().nullable().optional(),
    thumbnailSquarePath: z.string().nullable().optional(),
    /** For a collection without a link of its own, the picture of its first link season that has one. */
    linkImagePath: z.string().nullable().optional(),
    /** Your own yt-dlp options for this Collection, added after its Local Media Profile's. */
    ytdlpOptions: z.string().default(''),
    /** Its own yt-dlp options include --allow-unplayable-formats, so media protected by DRM can still be downloaded. */
    allowsUnplayableFormats: z.boolean().default(false),
    genre: z.string().nullable().optional(),
    contentRating: z.string().nullable().optional(),
    cookiesMode: z.enum(['automatic', 'never', 'always']).default('automatic'),
    /** Each new video with chapters becomes a season of its own, with an episode per chapter. */
    splitChapters: z.boolean().default(false),
    cookiesNeededUntil: ApiDateTimeSchema.nullable().optional(),
    checkFrequency: z.enum(['default', 'less_often', 'own']).default('default'),
    checkCron: z.string().nullable().optional(),
    creatorSlug: z.string().nullable().optional(),
    creatorTitle: z.string().nullable().optional(),
    creatorAvatarUrl: z.string().nullable().optional(),
    customMetadata: z.record(z.string(), z.string()).default({}),

    createdAt: ApiDateTimeSchema,
    updatedAt: ApiDateTimeSchema,
    /** Who added it, with user accounts on. */
    addedBy: z.string().nullable().optional(),
    /** How many of its downloads wait for its Move action. */
    movesWaiting: z.int().default(0),
})
export type CollectionRead = z.infer<typeof CollectionReadSchema>;


export const CollectionReadViewSchema = CollectionReadSchema.extend({
    years: z.string(),
    episodeCount: z.int(),
    /** When its oldest episode came out; null while it has none. */
    firstPublishedDate: ApiDateTimeSchema.nullable().optional(),
    /** How often its page was opened, for the Library's Often used order. */
    openCount: z.int(),
    /** When its page was last opened, for the Library's Recently used order; null when never. */
    lastOpenedAt: ApiDateTimeSchema.nullable().optional(),
});
export type CollectionReadView = z.infer<typeof CollectionReadViewSchema>;

/** What changing a collection's episode identification would do. */
export const CollectionIdentificationPreviewSchema = z.object({
    episodeIdentifier: z.enum(EpisodeIdentifierReg.values),
    episodes: z.number(),
    episodesRenumbered: z.number(),
    /** Every episode that gets a new number, newest first. */
    changes: z.array(IdentificationChangeSchema),
    becomeAuxiliary: z.number(),
    profiles: z.array(ProfileFilesChangeSchema),
    downloadProfiles: z.array(DownloadProfileChangeSchema),
    /** Why the change can't start now. */
    busy: z.string().nullable().default(null),
})
export type CollectionIdentificationPreview = z.infer<typeof CollectionIdentificationPreviewSchema>
