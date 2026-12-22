"""Verkleinerte WebP-Versionen der hochgeladenen Fotos.

Templates verlinken nur: Existiert das Thumbnail, zeigt die URL direkt auf die
Datei. Fehlt es, zeigt die URL auf die View `media_thumbnail`, die es einmalig
erzeugt. So muss kein Seitenaufruf auf die Bildberechnung warten.
"""
import logging
import os
import re
import tempfile
from pathlib import Path

from django.conf import settings
from django.urls import reverse
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

# Längste Seite in Pixeln
SIZES = {'card': 640, 'detail': 1600}

# Bei Änderungen an der Erzeugung erhöhen: Browser und Nginx cachen die Dateien ein Jahr.
VERSION = 'v2'


def _relative_path(name, size):
    # Die Endung bleibt im Namen, damit sich a.jpg und a.png nicht überschreiben
    return Path('compressed') / VERSION / f'{name}.{SIZES[size]}.webp'


def original_name(name):
    """Name des Originals zu einem Vorschaubild; andere Namen bleiben unverändert."""
    match = re.fullmatch(rf'compressed/{VERSION}/(.+)\.(?:{"|".join(map(str, SIZES.values()))})\.webp', name)
    return match[1] if match else name


def thumbnail_url(media, size):
    if media.media_type != 'photo':
        return ''
    relative = _relative_path(media.media_file.name, size)
    if (Path(settings.MEDIA_ROOT) / relative).exists():
        return media.media_file.storage.url(relative.as_posix())
    return reverse('media_thumbnail', args=[media.pk, size])


def create_thumbnail(media, size):
    """Erzeugt das Thumbnail und gibt dessen URL zurück (im Fehlerfall die des Originals)."""
    relative = _relative_path(media.media_file.name, size)
    target = Path(settings.MEDIA_ROOT) / relative
    if target.exists():
        return media.media_file.storage.url(relative.as_posix())

    longest = SIZES[size]
    temp_path = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(media.media_file.path) as image:
            # JPEGs gleich verkleinert dekodieren – spart bei Handyfotos viel Zeit und Speicher
            image.draft('RGB', (longest, longest))
            image = ImageOps.exif_transpose(image)
            has_alpha = image.mode in ('RGBA', 'LA', 'PA') or 'transparency' in image.info
            image = image.convert('RGBA' if has_alpha else 'RGB')
            image.thumbnail((longest, longest))

            # Erst fertig schreiben, dann umbenennen: niemand sieht je eine halbe Datei
            handle, temp_path = tempfile.mkstemp(dir=target.parent, suffix='.tmp')
            with os.fdopen(handle, 'wb') as temp_file:
                image.save(temp_file, 'WEBP', quality=78, method=4)
        os.chmod(temp_path, 0o644)
        os.replace(temp_path, target)
    except Exception:
        # Defekte oder fehlende Dateien dürfen die Seite nicht lahmlegen
        logger.warning('Thumbnail für Medium %s fehlgeschlagen', media.pk, exc_info=True)
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)
        return media.media_file.url
    return media.media_file.storage.url(relative.as_posix())


def delete_thumbnails(name):
    for size in SIZES:
        (Path(settings.MEDIA_ROOT) / _relative_path(name, size)).unlink(missing_ok=True)
