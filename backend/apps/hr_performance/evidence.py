"""Evidence handling for HR Performance: private files, checked on the way in.

Validation reuses the project's proven upload checks (apps.tasks.attachments.inspect_upload: the
extension must be PDF, PNG, JPG, XLSX or EML; at most 10 MB; the type is confirmed from the file's
own bytes; the browser's content type is never trusted). The rows live in this app's own table,
never in TaskAttachment. Files are stored under MEDIA_ROOT with a generated name (the user's
filename and path are never used) and are never exposed through a public URL: MEDIA_URL is not
routed, so the only way out is the permission-checked download view.

No malware scanning exists in this project and none is claimed here."""

from apps.tasks.attachments import ALLOWED_EXTENSIONS, MAX_BYTES, inspect_upload

MAX_EVIDENCE_PER_REVISION = 20  # provisional limit (decision D-10 is still open)

__all__ = ["ALLOWED_EXTENSIONS", "MAX_BYTES", "MAX_EVIDENCE_PER_REVISION", "inspect_upload"]
