"""File storage for job attachments (prints and markups).

`FileStore` is the seam IT replaces to keep the bytes somewhere approved (internal file storage or
a SharePoint library): implement put/get/delete against an opaque storage id and wire it in
`make_file_store`. The database keeps only metadata and the storage id, never a path.
"""

from cadence.files.sniff import ALLOWED_KINDS, safe_display_name, sniff
from cadence.files.store import (
    FileStore,
    LocalFileStore,
    MemoryFileStore,
    StorageError,
    make_file_store,
)

__all__ = [
    "ALLOWED_KINDS",
    "FileStore",
    "LocalFileStore",
    "MemoryFileStore",
    "StorageError",
    "make_file_store",
    "safe_display_name",
    "sniff",
]
