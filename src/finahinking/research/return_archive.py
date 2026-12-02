"""Scoped immutable receipts participate in normal workspace backup and restore."""

from .return_evidence import MAX_BYTES, validate_envelope
from .study_archive import StudyArchive

_archive = StudyArchive("return-evidence.sqlite3", MAX_BYTES, validate_envelope)
save, read, recent = _archive.save, _archive.read, _archive.recent
