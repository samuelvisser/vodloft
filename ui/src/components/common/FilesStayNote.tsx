/** Said where VODLoft would delete downloaded files while it only downloads new files. */
export default function FilesStayNote() {
    return (
        <p className="help">
            VODLoft only downloads new files, so it deletes no files: they stay on disk, and only their downloads go
            from VODLoft.
        </p>
    )
}
