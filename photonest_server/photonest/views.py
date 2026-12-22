import os
import re
import tempfile
import zipfile
from datetime import UTC
from urllib.parse import quote

from auditlog.models import LogEntry
from django.conf import settings as django_settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Max
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.datastructures import MultiValueDict
from django.utils.dateparse import parse_datetime
from django.utils.formats import date_format
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST, require_safe
from django.views.static import serve

from . import stats, thumbnails, uploads
from .filters import PostFilter
from .forms import ACCEPT, PostForm, ReportForm
from .models import Media, Post, SchoolClass
from .permissions import can_manage, can_view_file, is_moderator

moderator_required = permission_required('photonest.favor_post', raise_exception=True)


# ----------------------------------------------------------------------------
# Hilfsfunktionen
# ----------------------------------------------------------------------------

def redirect_back(request, fallback='gallery', gone=None):
    """Zurück zur Seite, von der die Aktion kam – aber nie zu fremden Hosts
    und nie zur Detailseite eines Posts, den es nicht mehr gibt (`gone`)."""
    target = request.POST.get('next', '')
    is_safe = target.startswith('/') and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    )
    if not is_safe or (gone and target.startswith(f'/posts/{gone}/')):
        return redirect(fallback)
    return redirect(target)


def wants_json(request):
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest'


def upload_response(request, form, url):
    """Antwort auf ein Upload-Formular, das per XHR (mit Fortschritt) gesendet wurde."""
    if form.is_valid():
        return JsonResponse({'redirect': url})
    errors = [message for field_errors in form.errors.values() for message in field_errors]
    return JsonResponse({'errors': errors}, status=400)


def uploaded_files(request):
    """Dateien aus dem Upload in Stücken oder, ohne JavaScript, direkt aus dem Formular."""
    if 'uploads' not in request.POST:
        return request.FILES
    return MultiValueDict({
        'media_files': uploads.collect(request.user, request.POST.getlist('uploads')),
    })


def get_visible_post(request, post_id):
    """Gemeldete Posts sehen bis zur Prüfung nur die Moderation und die Person selbst."""
    post = get_object_or_404(Post.objects.for_display(request.user), pk=post_id)
    if post.is_reported and not can_manage(request.user, post):
        raise Http404
    return post


def filter_gallery(request):
    post_filter = PostFilter(
        request.GET, queryset=Post.objects.for_display(request.user), request=request
    )
    # Eindeutige Reihenfolge, sonst tauchen Posts beim Nachladen doppelt oder gar nicht auf
    ordering = post_filter.qs.query.order_by or ('-uploaded_at',)
    return post_filter, post_filter.qs.order_by(*ordering, '-pk')


def paginate_gallery(request):
    post_filter, posts = filter_gallery(request)
    paginator = Paginator(posts, django_settings.PAGINATION_LIMIT)
    return post_filter, paginator.get_page(request.GET.get('page'))


def latest_post_id():
    """Ab hier gilt ein Post für die geöffnete Seite als neu. Vor den Posts selbst
    abfragen: Was dazwischen dazukommt, wird dann höchstens doppelt gemeldet."""
    return Post.objects.aggregate(latest=Max('pk'))['latest'] or 0


# ----------------------------------------------------------------------------
# Seiten
# ----------------------------------------------------------------------------

@login_required
def home(request):
    latest = latest_post_id()
    posts = Post.objects.visible().for_display(request.user)
    return render(request, 'photonest/sites/home.html', {
        'latest_post_id': latest,
        'newest_posts': posts.order_by('-uploaded_at', '-pk')[:4],
        'top_posts': posts.filter(_like_count__gt=0).order_by('-_like_count', '-uploaded_at')[:4],
    })


@login_required
def gallery(request):
    latest = latest_post_id()
    post_filter, page_obj = paginate_gallery(request)
    # Nur Felder, die es für diese Person gibt und die etwas einschränken
    active = [
        name for name in post_filter.form.fields
        if name != 'ordering' and request.GET.get(name)
    ]
    return render(request, 'photonest/sites/gallery.html', {
        'form': post_filter.form,
        'page_obj': page_obj,
        # Neue Posts gehören nur bei „Neueste zuerst“ sicher nach oben
        'latest_post_id': (
            latest if request.GET.get('ordering', '') in ('', '-uploaded_at') else None
        ),
        'active_filters': active,
        # Die Suche ist immer sichtbar und zählt nicht zu den eingeklappten Filtern
        'active_filter_count': len([name for name in active if name != 'q']),
    })


@login_required
def gallery_load_more(request):
    _, page_obj = paginate_gallery(request)
    return JsonResponse({
        'html': render_to_string(
            'photonest/elements/post_cards.html', {'posts': page_obj}, request=request
        ),
        'next_page': page_obj.next_page_number() if page_obj.has_next() else None,
    })


@login_required
@require_GET
def post_updates(request):
    """Hält eine geöffnete Seite aktuell: Likes und Verbleib der gezeigten Posts (`ids`)
    und alles, was mit denselben Filtern seit dem Post `after` dazugekommen ist."""
    latest = latest_post_id()
    shown = Post.objects.all() if is_moderator(request.user) else Post.objects.visible()
    ids = re.findall(r'\d{1,9}', request.GET.get('ids', ''))[:200]
    _, posts = filter_gallery(request)
    after = request.GET.get('after', '')
    limit = django_settings.PAGINATION_LIMIT
    fresh = list(posts.filter(pk__gt=after)[:limit + 1]) if re.fullmatch(r'\d{1,9}', after) else []
    too_many = len(fresh) > limit  # z. B. nach Tagen im Hintergrund: Dann hilft nur Neuladen
    return JsonResponse({
        'latest': latest,
        'total': posts.count(),
        'posts': {
            pk: reactions for pk, *reactions in shown.with_reactions(request.user)
            .filter(pk__in=ids).values_list('pk', '_like_count', 'is_liked', 'is_favored')
        },
        'too_many': too_many,
        'html': render_to_string(
            'photonest/elements/post_cards.html', {'posts': fresh}, request=request
        ) if fresh and not too_many else '',
    })


@login_required
def dashboard(request):
    def sorting(param, fields, default):
        value = request.GET.get(param, default)
        return value if value.lstrip('-') in fields and not value.startswith('--') else default

    tab = 'classes' if request.GET.get('tab') == 'classes' else 'users'
    context = {'tab': tab}
    if tab == 'users':
        sort = sorting(
            'sort_user', ('username', 'uploads_count', 'likes_received', 'uses_count'),
            '-likes_received',
        )
        context['rows'] = stats.user_ranking().filter(uploads_count__gt=0).order_by(sort, 'username')
    else:
        sort = sorting(
            'sort_class', ('class_name', 'total_uploads', 'total_likes', 'total_uses'),
            '-total_likes',
        )
        context['rows'] = stats.class_ranking().order_by(sort, 'class_name')
        context['school_year'] = stats.school_year()
    context['sort'] = sort
    # Ein Platz ergibt nur Sinn, wenn absteigend nach einer Kennzahl sortiert ist
    context['is_ranking'] = sort.startswith('-') and sort not in ('-username', '-class_name')
    return render(request, 'photonest/sites/dashboard.html', context)


@login_required
def profile(request):
    user = stats.user_ranking().get(pk=request.user.pk)
    return render(request, 'photonest/sites/profile.html', {
        'medals': stats.medal_progress(user),
        'own_posts': Post.objects.for_display(request.user)
        .filter(user=request.user).order_by('-uploaded_at', '-pk')[:4],
    })


@login_required
def settings(request):
    return render(request, 'photonest/sites/settings.html')


# ----------------------------------------------------------------------------
# Posts
# ----------------------------------------------------------------------------

@login_required
def view_post(request, post_id):
    return render(request, 'photonest/sites/view_post.html', {
        'post': get_visible_post(request, post_id),
    })


@login_required
def post_detail(request, post_id):
    """Nur der Inhalt der Detailansicht – wird in den Dialog der Galerie geladen."""
    return render(request, 'photonest/elements/post_detail.html', {
        'post': get_visible_post(request, post_id),
        'in_dialog': True,
    })


@login_required
def upload_form(request):
    """Upload-Formular; wird erst beim Öffnen des Dialogs geladen."""
    return render(request, 'photonest/elements/upload_form.html', {
        'form': PostForm(), 'accept': ACCEPT,
    })


@login_required
@require_POST
@uploads.json_upload_errors
def upload_chunk(request):
    """Ein Stück einer Datei, roh im Body. Erst create_post oder edit_post macht daraus Medien."""
    try:
        offset = int(request.GET.get('offset', ''))
        length = int(request.META.get('CONTENT_LENGTH') or 0)
    except ValueError:
        raise uploads.UploadError('Ungültiger Upload.') from None
    size = uploads.write_chunk(request.user, request.GET.get('id'), offset, length, request)
    return JsonResponse({'size': size})


@login_required
@require_POST
@uploads.json_upload_errors
def create_post(request):
    form = PostForm(request.POST, uploaded_files(request))
    if form.is_valid():
        form.save(user=request.user)
        messages.success(request, 'Dein Beitrag ist online.')
    elif not wants_json(request):
        messages.error(request, 'Hochladen fehlgeschlagen. Bitte prüfe deine Angaben.')

    response = redirect_back(request, fallback='home')
    return upload_response(request, form, response.url) if wants_json(request) else response


@login_required
@uploads.json_upload_errors
def edit_post(request, post_id):
    post = get_visible_post(request, post_id)
    if not can_manage(request.user, post):
        raise PermissionDenied

    form = PostForm(request.POST or None, uploaded_files(request) or None, instance=post)
    if request.method == 'POST':
        if form.is_valid():
            form.save()
            messages.success(request, 'Deine Änderungen sind gespeichert.')
        if wants_json(request):
            return upload_response(request, form, reverse('view_post', args=[post.pk]))
        if form.is_valid():
            return redirect('view_post', post_id=post.pk)

    return render(request, 'photonest/sites/edit_post.html', {
        'form': form, 'post': post, 'accept': ACCEPT,
    })


@login_required
@require_POST
def delete_post(request, post_id):
    post = get_object_or_404(Post, pk=post_id)
    if not can_manage(request.user, post):
        raise PermissionDenied
    post.delete()
    messages.success(request, 'Der Beitrag wurde gelöscht.')
    return redirect_back(request, gone=post_id)


@login_required
@require_POST
def like_post(request, post_id):
    post = get_object_or_404(Post, pk=post_id)
    liked = False
    if request.user != post.user:
        liked = not post.likes.filter(pk=request.user.pk).exists()
        post.likes.add(request.user) if liked else post.likes.remove(request.user)
    return JsonResponse({'active': liked, 'count': post.likes.count()})


@login_required
@moderator_required
@require_POST
def favor_post(request, post_id):
    post = get_object_or_404(Post, pk=post_id)
    favored = not post.favorites.filter(pk=request.user.pk).exists()
    post.favorites.add(request.user) if favored else post.favorites.remove(request.user)
    return JsonResponse({'active': favored})


@login_required
@require_POST
def report_post(request, post_id):
    post = get_object_or_404(Post, pk=post_id)
    form = ReportForm(request.POST)
    if form.is_valid():
        reason = form.cleaned_data['reason']
        number = request.POST.get('media_number', '')
        if number.isdecimal() and 0 < int(number) <= post.media_count:
            reason += f' (Foto/Video Nr. {int(number)})'
        post.report(user=request.user, reported_for=reason)
        messages.success(
            request, 'Danke für deine Meldung. Der Beitrag ist ausgeblendet, bis er geprüft wurde.'
        )
    else:
        messages.error(request, 'Melden fehlgeschlagen. Bitte gib eine Begründung an.')
    return redirect_back(request, gone=post_id)


@login_required
@moderator_required
@require_POST
def release_post(request, post_id):
    post = get_object_or_404(Post, pk=post_id)
    if post.is_reported:
        post.release()
        messages.success(request, 'Der Beitrag ist wieder für alle sichtbar.')
    return redirect_back(request)


@login_required
@moderator_required
@require_POST
def duplicate_post(request, post_id):
    copy = get_object_or_404(Post, pk=post_id).duplicate()
    messages.success(request, 'Der Beitrag wurde dupliziert. Das ist die Kopie.')
    return redirect('view_post', post_id=copy.pk)


FIELD_LABELS = {
    'user': 'Person', 'school_class': 'Klasse', 'description': 'Beschreibung',
    'uploaded_at': 'Hochgeladen am', 'is_used': 'Verwendet', 'used_in': 'Verwendet in',
    'used_at': 'Verwendet am', 'used_from': 'Verwendet von', 'is_reported': 'Gemeldet',
    'reported_from': 'Gemeldet von', 'reported_at': 'Gemeldet am',
    'reported_for': 'Meldegrund', 'media_files': 'Medien', 'id': 'ID',
}


@login_required
@moderator_required
def post_versions(request, post_id):
    post = get_object_or_404(Post.objects.select_related('user'), pk=post_id)
    versions = list(
        LogEntry.objects.filter(
            content_type=ContentType.objects.get_for_model(Post), object_id=post.pk
        ).select_related('actor').order_by('-timestamp')
    )

    names = {
        'user': {str(u.pk): u.get_full_name() or u.username for u in User.objects.all()},
        'school_class': {str(c.pk): c.class_name for c in SchoolClass.objects.all()},
    }
    plain_values = {'None': '', 'True': 'Ja', 'False': 'Nein'}

    def readable(field, value):
        value = str(value)
        if field in names:
            return names[field].get(value, plain_values.get(value, value))
        if field.endswith('_at') and (moment := parse_datetime(value)):
            # Auditlog speichert Zeitpunkte als UTC ohne Zeitzone
            if timezone.is_naive(moment):
                moment = moment.replace(tzinfo=UTC)
            return date_format(timezone.localtime(moment), 'j. F Y, H:i') + ' Uhr'
        return plain_values.get(value, value)

    for version in versions:
        version.changed_fields = []
        for field, change in version.changes_dict.items():
            row = {'label': FIELD_LABELS.get(field, field)}
            if isinstance(change, dict):  # Many-to-many: hinzugefügte/entfernte Objekte
                objects = ', '.join(str(o) for o in change.get('objects', []))
                row['old' if change.get('operation') == 'delete' else 'new'] = objects
            else:
                row['old'], row['new'] = (readable(field, value) for value in change)
            version.changed_fields.append(row)

    return render(request, 'photonest/sites/view_post_versions.html', {
        'post': post, 'versions': versions,
    })


# ----------------------------------------------------------------------------
# Medien
# ----------------------------------------------------------------------------

@login_required
@require_safe
def media_file(request, name):
    """Gibt eine Datei frei. Die Übertragung selbst übernimmt Nginx (X-Accel-Redirect)."""
    if not can_view_file(request.user, thumbnails.original_name(name)):
        raise Http404
    if django_settings.DEBUG:
        response = serve(request, name, document_root=django_settings.MEDIA_ROOT)
    else:
        response = HttpResponse()
        del response['Content-Type']  # Nginx bestimmt ihn anhand der Dateiendung
        response['X-Accel-Redirect'] = django_settings.MEDIA_ACCEL_URL + quote(name)
    # Nur der eigene Browser darf die Datei behalten, kein gemeinsamer Cache
    patch_cache_control(response, private=True, max_age=365 * 24 * 60 * 60, immutable=True)
    return response


@login_required
@require_GET
def media_thumbnail(request, media_id, size):
    if size not in thumbnails.SIZES:
        raise Http404
    media = get_object_or_404(Media, pk=media_id, media_type='photo')
    if not can_view_file(request.user, media.media_file.name):
        raise Http404
    return redirect(thumbnails.create_thumbnail(media, size))


@login_required
@moderator_required
def download_all_post_media(request, post_id):
    post = get_object_or_404(Post.objects.select_related('user', 'school_class'), pk=post_id)
    media_files = list(post.media_files.all())
    date_format = '%d.%m.%Y %H:%M'
    as_of = f"(Stand: {timezone.localtime().strftime(date_format)})"

    # Ab 20 MB auf die Platte statt in den Arbeitsspeicher
    archive = tempfile.SpooledTemporaryFile(max_size=20 * 1024 * 1024)
    missing = 0
    # Fotos und Videos sind schon komprimiert, erneutes Packen kostet nur Zeit
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_STORED) as zipf:
        for number, media in enumerate(media_files, 1):
            path = media.media_file.path
            if os.path.exists(path):
                # Nummer voranstellen: gleiche Dateinamen würden sich sonst überschreiben
                zipf.write(path, f'{number:02d}_{os.path.basename(path)}')
            else:
                missing += 1
        info = [
            f'Post ID: {post.pk}',
            f'User: {post.user.username}',
            f'Beschreibung: {post.description}',
            f'Anzahl Medien: {len(media_files)}',
            f'Klasse: {post.school_class.class_name}',
            f'Erstellt am: {timezone.localtime(post.uploaded_at).strftime(date_format)}',
            f'Likes: {post.likes.count()} {as_of}',
            f'Favoriten: {post.favorites.count()} {as_of}',
        ]
        if missing:
            info.append(f'Achtung: {missing} Datei(en) fehlen auf dem Server.')
        zipf.writestr('info.txt', '\n'.join(info) + '\n')

    archive.seek(0)
    post.mark_as_used(used_in='download', used_from=request.user)
    return FileResponse(archive, as_attachment=True, filename=f'post_{post_id}_media.zip')


@login_required
@moderator_required
def download_single_media(request, media_id):
    media = get_object_or_404(Media, pk=media_id)
    try:
        file = open(media.media_file.path, 'rb')
    except FileNotFoundError:
        raise Http404('Die Datei fehlt auf dem Server.')

    for post in media.posts.all():
        post.mark_as_used(used_in='download', used_from=request.user)
    return FileResponse(file, as_attachment=True)


@login_required
@require_POST
def delete_media(request, media_id):
    media = get_object_or_404(Media, pk=media_id)
    post = media.posts.select_related('user').first()
    if post is None or not can_manage(request.user, post):
        raise PermissionDenied

    if post.media_count > 1:
        media.delete()
        messages.success(request, 'Das Medium wurde entfernt.')
    else:
        messages.error(
            request, 'Das letzte Medium kann nicht entfernt werden. Lösche stattdessen den Beitrag.'
        )
    return redirect('edit_post', post_id=post.pk)


# ----------------------------------------------------------------------------
# Betrieb
# ----------------------------------------------------------------------------

def healthz(request):
    """Für den Healthcheck in docker-compose: läuft die App und antwortet die DB?"""
    with connection.cursor() as cursor:
        cursor.execute('SELECT 1')
    return HttpResponse('ok', content_type='text/plain')
