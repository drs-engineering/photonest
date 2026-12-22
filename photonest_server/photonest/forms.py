import os

import magic
from django import forms
from django.conf import settings
from django.db import transaction
from django.db.models import Max

from .models import Media, Post
from .uploads import max_bytes, size_label

PHOTO_EXTENSIONS = ('jpg', 'jpeg', 'png', 'webp')
VIDEO_EXTENSIONS = ('mp4', 'm4v', 'mov', 'webm')
PHOTO_MIME_TYPES = ('image/jpeg', 'image/png', 'image/webp')

# Für das accept-Attribut des Dateifelds
ACCEPT = ','.join(f'.{ext}' for ext in PHOTO_EXTENSIONS + VIDEO_EXTENSIONS)


def detect_media_type(file):
    """'photo' oder 'video' – geprüft anhand von Endung und tatsächlichem Inhalt."""
    extension = os.path.splitext(file.name)[1].lstrip('.').lower()
    if extension not in PHOTO_EXTENSIONS + VIDEO_EXTENSIONS:
        raise forms.ValidationError(
            f'„{file.name}“: Dieser Dateityp wird nicht unterstützt. '
            'Erlaubt sind JPG, PNG, WebP, MP4, MOV und WebM.'
        )

    file.seek(0)
    mime = magic.from_buffer(file.read(4096), mime=True)
    file.seek(0)

    if extension in PHOTO_EXTENSIONS:
        if mime in PHOTO_MIME_TYPES:
            return 'photo'
    # libmagic erkennt nicht jede Video-Variante, daher hier nur Offensichtliches ablehnen
    elif not mime.startswith(('image/', 'text/')):
        return 'video'
    raise forms.ValidationError(
        f'„{file.name}“ ist beschädigt oder enthält ein anderes Format als die Endung angibt.'
    )


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleMediaField(forms.FileField):
    """Mehrere Fotos/Videos; clean() liefert eine Liste aus (Datei, Medientyp)."""
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data] if data else []
        if self.required and not files:
            raise forms.ValidationError('Bitte wähle mindestens ein Foto oder Video aus.')
        single_clean = super().clean
        errors, result = [], []
        for file in files:
            try:
                file = single_clean(file, initial)
                result.append((file, detect_media_type(file)))
            except forms.ValidationError as error:
                errors.extend(error.messages)
        if errors:
            raise forms.ValidationError(errors)
        return result


class PostForm(forms.ModelForm):
    """Erstellt und bearbeitet Posts; beim Bearbeiten sind neue Medien optional."""
    media_files = MultipleMediaField(label='Fotos und Videos')

    class Meta:
        model = Post
        fields = ['school_class', 'description']
        labels = {'school_class': 'Klasse', 'description': 'Beschreibung'}
        widgets = {
            'description': forms.Textarea(attrs={
                'rows': 3,
                'placeholder': 'Was ist zu sehen? Wer, wo, wann?',
            }),
        }
        error_messages = {
            'school_class': {'required': 'Bitte wähle eine Klasse aus.'},
            'description': {'required': 'Bitte beschreibe kurz, was zu sehen ist.'},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.existing_media = self.instance.media_count if self.instance.pk else 0
        self.fields['media_files'].required = not self.existing_media
        self.fields['school_class'].empty_label = 'Klasse wählen'

    @property
    def remaining_media(self):
        return max(0, settings.MAX_MEDIA_PER_POST - self.existing_media)

    def clean_media_files(self):
        files = self.cleaned_data['media_files']
        if len(files) > self.remaining_media:
            raise forms.ValidationError(
                f'Ein Post kann höchstens {settings.MAX_MEDIA_PER_POST} Medien enthalten. '
                f'Du kannst noch {self.remaining_media} hinzufügen, ausgewählt sind {len(files)}.'
            )
        if sum(file.size for file, _ in files) > max_bytes():
            raise forms.ValidationError(
                f'Zusammen sind höchstens {size_label(settings.MAX_UPLOAD_MB)} pro Beitrag möglich.'
            )
        return files

    @transaction.atomic
    def save(self, user=None):
        post = super().save(commit=False)
        if user is not None:
            post.user = user
        post.save()

        last = post.media_files.aggregate(last=Max('order'))['last']
        first_order = 0 if last is None else last + 1
        for order, (file, media_type) in enumerate(self.cleaned_data['media_files'], first_order):
            post.media_files.add(
                Media.objects.create(media_file=file, media_type=media_type, order=order)
            )
        return post


class ReportForm(forms.Form):
    # Die Datenbankspalte fasst 255 Zeichen, inklusive angehängter Mediennummer
    reason = forms.CharField(
        label='Begründung',
        max_length=220,
        widget=forms.Textarea(attrs={
            'rows': 3,
            'placeholder': 'Zum Beispiel: Eine Person ist ohne Einverständnis zu sehen.',
        }),
    )
