from django.core.management.base import BaseCommand

from photonest.models import Media
from photonest.thumbnails import SIZES, create_thumbnail


class Command(BaseCommand):
    help = (
        'Erzeugt fehlende Vorschaubilder im Voraus. Optional: Ohne diesen Befehl '
        'entstehen sie beim ersten Ansehen.'
    )

    def handle(self, *args, **options):
        photos = Media.objects.filter(media_type='photo')
        for media in photos.iterator():
            for size in SIZES:
                create_thumbnail(media, size)
        self.stdout.write(self.style.SUCCESS(f'{photos.count()} Fotos geprüft.'))
