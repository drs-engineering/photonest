import io
import math
import random
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from PIL import Image, ImageDraw

from photonest.models import Media, Post, SchoolClass

CLASSES = [
    ('1AHIT', '#015AAA'), ('2BHIT', '#015AAA'), ('3AHET', '#FEC210'), ('4AHET', '#FEC210'),
    ('3BHWIM', '#F7931D'), ('5AHMBA', '#EE3D3C'), ('1AFME', '#8BC63E'),
]
STUDENTS = [
    'anna.huber', 'lukas.gruber', 'sophie.wagner', 'jonas.steiner', 'lena.moser',
    'felix.berger', 'emma.hofer', 'paul.leitner',
]
DESCRIPTIONS = [
    'Projekttag in der Werkstatt', 'Laborübung Elektrotechnik mit neuem Messplatz',
    'Unser Robotik-Team beim Landeswettbewerb: großartiger dritter Platz!',
    'Exkursion ins Technische Museum Wien', 'Sportwoche: erster Tag auf dem Berg',
    'Tag der offenen Tür, reger Andrang am Stand der Informatik', 'Maturaball: der Saal ist fertig',
    'Schulfest im Innenhof bei bestem Wetter. Danke an alle, die beim Aufbau geholfen haben!',
    'Diplomarbeit: der Prototyp fährt zum ersten Mal',
]
SKIES = [
    ((255, 176, 92), (255, 226, 170)), ((92, 160, 214), (214, 236, 246)),
    ((60, 72, 128), (238, 142, 122)), ((120, 190, 190), (250, 240, 205)),
]


def landscape(rng, width, height):
    """Einfaches Landschaftsbild als Platzhalter für ein echtes Foto."""
    top, bottom = rng.choice(SKIES)
    sky = Image.new('RGB', (1, 64))
    for y in range(64):
        sky.putpixel((0, y), tuple(int(a + (b - a) * y / 63) for a, b in zip(top, bottom)))
    image = sky.resize((width, height), Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(image)
    radius = width // rng.randint(9, 14)
    x, y = rng.randint(width // 5, width * 4 // 5), rng.randint(height // 6, height // 3)
    draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=(255, 246, 214))

    green = rng.randint(80, 130)
    for layer in range(4):
        base, phase = height * (0.48 + layer * 0.14), rng.random() * 6
        size = height * 0.09 / (1 + layer * 0.3)
        ridge = [
            (px, base + size * (math.sin(px / width * 5 + phase) + 0.4 * math.sin(px / width * 13 + phase)))
            for px in range(0, width + 20, 20)
        ]
        shade = 1 - layer * 0.2
        color = (int((110 - layer * 18) * shade), int((green + 40) * shade), int(120 * shade))
        draw.polygon([(0, height), *ridge, (width, height)], fill=color)

    buffer = io.BytesIO()
    image.save(buffer, 'JPEG', quality=85)
    return ContentFile(buffer.getvalue(), name='demo.jpg')


class Command(BaseCommand):
    help = 'Legt Demo-Konten und -Beiträge für die lokale Entwicklung an (nur mit DJANGO_DEBUG=True).'

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('Demo-Daten gibt es nur mit DJANGO_DEBUG=True.')
        if Post.objects.exists():
            self.stdout.write('Es gibt schon Beiträge, nichts zu tun.')
            return

        rng = random.Random(7)
        classes = [
            SchoolClass.objects.get_or_create(class_name=name, defaults={'color': color})[0]
            for name, color in CLASSES
        ]

        def account(username, **extra):
            first, _, last = username.partition('.')
            user, created = User.objects.get_or_create(username=username, defaults={
                'first_name': first.title(), 'last_name': last.title(), **extra,
            })
            if created:
                user.set_password('demo')
                user.save()
            return user

        account('admin', is_staff=True, is_superuser=True)
        moderator = account('maria.mayer')
        moderator.user_permissions.add(Permission.objects.get(codename='favor_post'))
        students = [account(name) for name in STUDENTS]

        for index in range(40):
            author = rng.choice(students)
            post = Post.objects.create(
                user=author, school_class=rng.choice(classes),
                description=DESCRIPTIONS[index % len(DESCRIPTIONS)],
                uploaded_at=timezone.now() - timedelta(hours=index * 19 + 1),
            )
            for order in range(rng.choice([1, 1, 2, 3, 5])):
                size = (1200, 1600) if rng.random() < 0.6 else (1600, 1200)
                post.media_files.add(Media.objects.create(
                    media_file=landscape(rng, *size), media_type='photo', order=order
                ))
            others = [user for user in [moderator, *students] if user != author]
            post.likes.set(rng.sample(others, rng.randint(0, len(others))))
            if index % 7 == 3:
                post.favorites.add(moderator)
            if index % 6 == 2:
                post.mark_as_used(used_from=moderator, used_in='download')
            if index in (4, 15):
                post.report(user=rng.choice(others), reported_for='Eine Person möchte nicht gezeigt werden.')

        self.stdout.write(self.style.SUCCESS(
            'Demo-Daten angelegt. Anmelden mit Passwort „demo“ als admin, '
            'maria.mayer (Social Media) oder anna.huber (Schülerin).'
        ))
