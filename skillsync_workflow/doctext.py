"""Reading project documents (plans, specs, checkpoints, notes): plain text, text with every secret masked, and a file below a base
directory through `doc_open` (no link on the way is followed). Moved from `dashboard` in M3 (CORE-2110-M3) so that `workflow` reads
documents without importing the status page; `dashboard` imports these names from here."""
from . import doc_open
from .common import decode_text, redact_markdown_source

MAX_DOC_BYTES = 2_000_000

MASK_MARGIN = 4096   # bytes read beyond a limit so that a secret on the limit is masked whole (see `read_masked`)



def read_text(path, limit=MAX_DOC_BYTES):
    with open(path, 'rb') as handle:
        return decode_text(handle.read(limit))



def read_inside(base, path, limit=MAX_DOC_BYTES):
    """The first `limit` bytes of the regular file `path` below `base`, read through `doc_open` (no link on the way is followed, the file that was
    opened is the file that is read); `OSError` for everything it refuses. `base` is the project root, or the directory the file belongs to
    (the git directory, the prototype directory) where the caller has no root."""
    with doc_open.open_doc(base, path) as doc:
        return doc.read(limit)



def read_masked(path, limit=MAX_DOC_BYTES, root=None, doc=None):
    """`read_text` with every secret masked (`common.redact_markdown_source`: also a secret that Markdown marks split) in the WHOLE text, right after reading and before any parser cuts, splits or
    trims it: a key before a cut keeps masking its value, and a secret from the environment is replaced while it is still in one piece.
    The text of plans, specs, checkpoints and notes goes through this reader; the final `redact` of the status stays as the second layer.
    The byte limit is applied AFTER the masking: `MASK_MARGIN` more bytes are read, so a secret that lies on the limit is whole when it is masked
    (a longer one is cut by the margin and is no longer a secret of this machine), and only then the text is cut to `limit` bytes.
    `root` and `doc` (positional, after `limit`: the test doubles of this function take only positional arguments) switch the read to
    `doc_open`: no link on the way is followed, `OSError` for what it refuses; `doc` is a handle the caller keeps (its `sha` and `info` come from it)."""
    if root is None and doc is None:
        with open(path, 'rb') as handle:
            data = handle.read(limit + MASK_MARGIN)
    else:   # through the reader that follows no link (`doc_open`): the handle `doc` of the caller, or one opened here and closed here
        opened = doc is None
        doc = doc_open.open_doc(root, path) if opened else doc
        try:
            data = doc.read(limit + MASK_MARGIN)
        finally:
            if opened:
                doc.close()
    text = redact_markdown_source(decode_text(data))
    return text.encode('utf-8')[:limit].decode('utf-8', 'ignore') if len(data) > limit else text
