/** Said where VODLoft would delete downloaded files while it leaves them as they are. */
export default function LeftFilesNote() {
    return (
        <p className="help">
            VODLoft doesn't change downloaded files, so it doesn't delete them itself. Instead, it shows you how to
            delete them, and then removes their downloads.
        </p>
    )
}
