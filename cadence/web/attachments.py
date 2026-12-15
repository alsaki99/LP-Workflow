"""Staging of files attached to a send-back or a delivery. Separate from the Admin import path.

Order of events: validate every file, write the bytes to the store, then (in the caller) write the
decision and the file rows in one database transaction. Whatever happens, bytes that no record
points at are deleted afterwards, so a failure leaves no decision and no orphan."""

from __future__ import annotations

import hashlib
import logging
import secrets
from dataclasses import dataclass, field

from fastapi import UploadFile

from cadence.files import ALLOWED_KINDS, StorageError, safe_display_name, sniff
from cadence.files.samples import SAMPLE_LABELS, SAMPLE_PREFIX
from cadence.store import job_files
from cadence.web.deps import AppContext

log = logging.getLogger("cadence.files")

RESELECT = "Your entries are kept. Choose the files again: the browser does not hold on to them."


class AttachmentError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass
class Staged:
    files: list[job_files.NewFile] = field(default_factory=list)
    stored: list[str] = field(default_factory=list)  # ids written to the store by this request


def chosen(uploads: list | None) -> list[UploadFile]:
    return [u for u in (uploads or []) if getattr(u, "filename", "")]


def names_of(uploads: list | None) -> list[str]:
    return [safe_display_name(u.filename) for u in chosen(uploads)]


def stage(
    c: AppContext,
    uploads: list[UploadFile],
    samples: list[str] | None = None,
    emailed: bool = False,
) -> Staged:
    """Validate and store the chosen files. Raises AttachmentError (nothing is left stored)."""
    out = Staged()
    uploads = chosen(uploads)
    label = job_files.EMAILED if emailed else job_files.RECORDED
    try:
        if c.settings.auth_mode == "demo":
            if uploads:
                raise AttachmentError(
                    "The hosted demo does not keep uploaded files. Tick a sample file instead."
                )
            for variant in dict.fromkeys(samples or []):
                if variant not in SAMPLE_LABELS:
                    continue
                storage_id = f"{SAMPLE_PREFIX}{variant}-{secrets.token_hex(8)}"
                data = c.files.read(storage_id)
                out.files.append(
                    job_files.NewFile(
                        "sample-markup.pdf",
                        len(data),
                        ALLOWED_KINDS["pdf"][0],
                        hashlib.sha256(data).hexdigest(),
                        storage_id,
                        label,
                    )
                )
            return out
        if len(uploads) > c.settings.max_files_per_save:
            raise AttachmentError(
                f"Attach at most {c.settings.max_files_per_save} files at a time."
            )
        limit = c.settings.max_file_mb * 1024 * 1024
        allowed = [k for k in c.settings.allowed_file_kinds if k in ALLOWED_KINDS]
        pending = []
        for upload in uploads:
            shown = safe_display_name(upload.filename)
            data = upload.file.read(limit + 1)
            if len(data) > limit:
                raise AttachmentError(f"{shown} is over the {c.settings.max_file_mb} MB limit.")
            if not data:
                raise AttachmentError(f"{shown} is empty.")
            kind = sniff(data)
            if kind is None or kind not in allowed:
                raise AttachmentError(
                    f"{shown} is not an accepted file type. Use "
                    + ", ".join(k.upper() for k in allowed)
                    + "."
                )
            pending.append((safe_display_name(upload.filename, kind), kind, data))
        for name, kind, data in pending:
            try:
                storage_id = c.files.put(data)
            except StorageError:
                raise AttachmentError(
                    "The file could not be saved, so nothing was recorded. Try again in a moment."
                ) from None
            out.stored.append(storage_id)
            out.files.append(
                job_files.NewFile(
                    name,
                    len(data),
                    ALLOWED_KINDS[kind][0],
                    hashlib.sha256(data).hexdigest(),
                    storage_id,
                    label,
                )
            )
        return out
    except AttachmentError:
        release(c, out)
        raise


def release(c: AppContext, staged: Staged) -> None:
    """Delete stored bytes that no file record points at (after a failure or a repeated request)."""
    if not staged.stored:
        return
    try:
        keep = job_files.linked_storage_ids(c.sessions, staged.stored)
    except (
        Exception
    ):  # if the database cannot say, leave the bytes rather than risk deleting kept ones
        log.warning("could not check stored files before cleanup")
        return
    for storage_id in staged.stored:
        if storage_id not in keep:
            c.files.delete(storage_id)
