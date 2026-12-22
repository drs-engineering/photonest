"""Uploads in kleinen Stücken.

Der Browser schickt jede Datei in Stücken von wenigen MB. So greift keine Größengrenze eines
Webservers oder Proxys, und nach einem Verbindungsabbruch geht es beim letzten Stück weiter.
Die Stücke sammeln sich in MEDIA_ROOT/staging. Beim Absenden des Formulars wird die fertige Datei
nur noch an ihren Platz verschoben, auch große Videos sind also sofort gespeichert.
"""
import functools
import json
import logging
import re
import shutil
import time
from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import UploadedFile
from django.http import JsonResponse

logger = logging.getLogger(__name__)

# Muss zu CHUNK_BYTES in app.js passen
CHUNK_BYTES = 5 * 1024 * 1024
# So viel Speicherplatz bleibt immer frei, damit Datenbank und System weiterlaufen
RESERVED_BYTES = 1024 ** 3
ABANDONED_AFTER = 24 * 60 * 60


class UploadError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def json_upload_errors(view):
    """Antwortet auf einen UploadError so, wie es das Upload-Formular erwartet."""
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except UploadError as error:
            return JsonResponse({'errors': [str(error)]}, status=error.status)
    return wrapper


class StagedFile(UploadedFile):
    """Fertig übertragene Datei. Dank temporary_file_path verschiebt Django sie, statt zu kopieren."""
    def __init__(self, path, name):
        super().__init__(file=open(path, 'rb'), name=name, size=path.stat().st_size)
        self.path = str(path)

    def temporary_file_path(self):
        return self.path


def max_bytes():
    return settings.MAX_UPLOAD_MB * 1024 * 1024


def size_label(megabytes):
    """2000 -> '2 GB', 1500 -> '1,5 GB', 200 -> '200 MB'"""
    if megabytes >= 1000:
        return f'{megabytes / 1000:.1f}'.removesuffix('.0').replace('.', ',') + ' GB'
    return f'{megabytes} MB'


def _staging_root():
    return Path(settings.MEDIA_ROOT) / 'staging'


def _staged_path(user, upload_id):
    if not re.fullmatch(r'[0-9a-f]{32}', str(upload_id)):
        raise UploadError('Ungültiger Upload.')
    return _staging_root() / str(user.pk) / upload_id


def _remove_abandoned():
    for path in _staging_root().glob('*/*'):
        try:
            if time.time() - path.stat().st_mtime > ABANDONED_AFTER:
                path.unlink()
        except FileNotFoundError:
            pass  # ein anderer Prozess war schneller


def write_chunk(user, upload_id, offset, length, stream):
    """Schreibt ein Stück ab `offset`. Dasselbe Stück darf nach einem Abbruch noch einmal kommen."""
    path = _staged_path(user, upload_id)
    if not 0 < length <= CHUNK_BYTES or offset < 0:
        raise UploadError('Ungültiger Upload.')
    if offset + length > max_bytes():
        raise UploadError(f'Mehr als {size_label(settings.MAX_UPLOAD_MB)} sind nicht möglich.')

    if offset == 0:
        _remove_abandoned()
        path.parent.mkdir(parents=True, exist_ok=True)
    if offset > (path.stat().st_size if path.exists() else 0):
        raise UploadError('Der Anfang der Datei fehlt auf dem Server.', status=409)
    if shutil.disk_usage(path.parent).free < RESERVED_BYTES + length:
        logger.error('Upload abgelehnt: Auf %s ist zu wenig Speicherplatz frei', path.parent)
        raise UploadError(
            'Auf dem Server ist kein Speicherplatz mehr frei. Bitte gib deiner Lehrkraft Bescheid.',
            status=507,
        )

    with open(path, 'r+b' if path.exists() else 'wb') as file:
        file.seek(offset)
        file.truncate()
        shutil.copyfileobj(stream, file, 1024 * 1024)
        return file.tell()


def collect(user, entries):
    """Dateien zu den Angaben aus dem Formular: JSON mit id, name und size."""
    files = []
    for entry in entries:
        try:
            data = json.loads(entry)
            upload_id, name, size = data['id'], str(data['name']), int(data['size'])
        except (ValueError, TypeError, KeyError):
            raise UploadError('Ungültiger Upload.') from None
        path = _staged_path(user, upload_id)
        if not path.exists() or path.stat().st_size != size:
            raise UploadError(
                f'„{name}“ wurde nicht vollständig übertragen. Bitte wähle die Datei noch einmal aus.'
            )
        files.append(StagedFile(path, name))
    return files
