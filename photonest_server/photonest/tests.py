import io
import json
import os
import re
import tempfile
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.contrib.staticfiles import finders
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from . import stats, uploads
from .models import Media, Post, SchoolClass
from .templatetags.photonest_tags import contrast_color

XHR = {'headers': {'x-requested-with': 'XMLHttpRequest'}}


def photo(name='foto.jpg', size=(1200, 900), image_format='JPEG', mode='RGB', **save_args):
    buffer = io.BytesIO()
    Image.new(mode, size, (200, 120, 40) if mode == 'RGB' else (200, 120, 40, 0)).save(
        buffer, image_format, **save_args
    )
    return SimpleUploadedFile(name, buffer.getvalue())


@override_settings(
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
    STORAGES={
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    },
)
class PhotonestTestCase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        media = tempfile.TemporaryDirectory(prefix='photonest-test-')
        cls.addClassCleanup(media.cleanup)
        cls.media_root = media.name
        cls.enterClassContext(override_settings(MEDIA_ROOT=cls.media_root))

    @classmethod
    def setUpTestData(cls):
        cls.student = User.objects.create_user('anna.huber', first_name='Anna', last_name='Huber')
        cls.other = User.objects.create_user('lukas.gruber')
        cls.moderator = User.objects.create_user('maria.mayer')
        cls.moderator.user_permissions.add(Permission.objects.get(codename='favor_post'))
        cls.school_class = SchoolClass.objects.create(class_name='3AHIT', color='#015AAA')

    def setUp(self):
        self.client.force_login(self.student)

    def make_post(self, user=None, media=1, **fields):
        post = Post.objects.create(
            user=user or self.student, school_class=self.school_class,
            **{'description': 'Projekttag', **fields},
        )
        for order in range(media):
            post.media_files.add(
                Media.objects.create(media_file=photo(), media_type='photo', order=order)
            )
        return post

    def upload(self, *files, **data):
        payload = {
            'school_class': self.school_class.pk, 'description': 'Neu', 'next': '/gallery',
            'media_files': files, **data,
        }
        return self.client.post(reverse('create_post'), payload, **XHR)


class PageTests(PhotonestTestCase):
    def test_all_pages_render_for_every_role(self):
        post = self.make_post()
        self.make_post(user=self.other, is_reported=True, reported_for='Grund')
        pages = [
            '/', '/gallery', '/gallery?only_mine=on&q=projekt', '/gallery/load-more/?page=1',
            '/dashboard', '/dashboard?tab=classes', '/profile', '/settings', '/docu/',
            '/posts/upload-form/', f'/posts/{post.pk}/view/', f'/posts/{post.pk}/detail/',
        ]
        for user in (self.student, self.moderator):
            self.client.force_login(user)
            for url in pages:
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)

    def test_arrows_only_with_several_media(self):
        for count in (1, 2):
            response = self.client.get(reverse('post_detail', args=[self.make_post(media=count).pk]))
            self.assertEqual('data-carousel-next' in response.content.decode(), count > 1)

    def test_login_required(self):
        self.client.logout()
        for url in ('/', '/gallery', '/dashboard', '/profile', '/posts/upload-form/'):
            self.assertRedirects(self.client.get(url), f'/accounts/login/?next={url}')

    def test_public_pages(self):
        self.client.logout()
        for url in ('/accounts/login/', '/docu/', '/healthz'):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_every_icon_used_exists_in_sprite(self):
        sprite = Path(finders.find('photonest/icons.svg')).read_text()
        available = set(re.findall(r'<symbol id="([^"]+)"', sprite))
        used = set()
        for template in Path(settings.BASE_DIR).glob('*/templates/**/*.html'):
            text = template.read_text()
            used |= set(re.findall(r'{% icon "([^"]+)"', text))
            used |= set(re.findall(r'symbol="([^"]+)"', text))
        used |= {medal['icon'] for medal in stats.medal_progress(
            stats.user_ranking().get(pk=self.student.pk)
        )}
        self.assertTrue(used)
        self.assertEqual(used - available, set())

    def test_device_setting_does_not_override_the_chosen_theme(self):
        css = Path(settings.BASE_DIR, 'theme/static_src/src/styles.css').read_text()
        self.assertNotRegex(css, r'--prefersdark|prefersdark:\s*true')

    def test_medal_images_exist(self):
        for medal in stats.medal_progress(stats.user_ranking().get(pk=self.student.pk)):
            for tier in medal['tiers']:
                self.assertIsNotNone(finders.find(tier['image']), tier['image'])

    def test_gallery_query_count_does_not_grow_with_posts(self):
        self.client.force_login(self.moderator)
        self.make_post(media=2)
        self.client.get('/gallery')  # Session und Rechte einmalig laden
        with self.assertNumQueries(FuzzyMax(16)):
            self.client.get('/gallery')
        for _ in range(8):
            self.make_post(user=self.other, media=2)
        with self.assertNumQueries(FuzzyMax(16)):
            self.client.get('/gallery')


class FuzzyMax(int):
    """Obergrenze für assertNumQueries (vergleicht mit == )."""
    def __eq__(self, executed):
        return executed <= int(self)
    __hash__ = int.__hash__


class UploadTests(PhotonestTestCase):
    def test_upload_keeps_order_and_redirects_back(self):
        response = self.upload(photo('b.jpg'), photo('a.png', image_format='PNG'))
        self.assertEqual(response.json(), {'redirect': '/gallery'})
        post = Post.objects.get()
        self.assertEqual(post.user, self.student)
        self.assertEqual([m.order for m in post.media_files.all()], [0, 1])
        self.assertIn('b', post.media_files.first().media_file.name)

    def test_invalid_files_are_rejected_without_leaving_a_post(self):
        cases = [
            SimpleUploadedFile('notiz.txt', b'hallo'),
            SimpleUploadedFile('kaputt.jpg', b'kein bild'),
            SimpleUploadedFile('bild.svg', b'<svg onload="alert(1)"/>'),
            SimpleUploadedFile('text.mp4', b'kein video'),
        ]
        for file in cases:
            with self.subTest(file=file.name):
                response = self.upload(photo(), file)
                self.assertEqual(response.status_code, 400)
                self.assertIn(file.name, response.json()['errors'][0])
        self.assertFalse(Post.objects.exists())

    def test_at_least_one_file_is_required(self):
        self.assertEqual(self.upload().status_code, 400)
        self.assertFalse(Post.objects.exists())

    @override_settings(MAX_MEDIA_PER_POST=2)
    def test_media_limit_applies_to_create_and_edit(self):
        self.assertEqual(self.upload(photo(), photo(), photo()).status_code, 400)
        post = self.make_post(media=1)
        url, data = reverse('edit_post', args=[post.pk]), {
            'school_class': self.school_class.pk, 'description': 'x',
        }
        response = self.client.post(url, {**data, 'media_files': [photo(), photo()]}, **XHR)
        self.assertEqual(response.status_code, 400)
        response = self.client.post(url, {**data, 'media_files': [photo()]}, **XHR)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([m.order for m in post.media_files.all()], [0, 1])

    def test_redirect_never_leaves_the_site(self):
        for target in ('https://evil.example/', '//evil.example/', 'javascript:alert(1)'):
            response = self.upload(photo(), next=target)
            self.assertEqual(response.json(), {'redirect': '/'})


class ChunkedUploadTests(PhotonestTestCase):
    ID = 'a' * 32

    def setUp(self):
        super().setUp()
        self.media_root = self.enterContext(tempfile.TemporaryDirectory(prefix='photonest-test-'))
        self.enterContext(override_settings(MEDIA_ROOT=self.media_root))

    def chunk(self, offset, content, upload_id=ID):
        return self.client.post(
            f'/posts/upload/?id={upload_id}&offset={offset}', content,
            content_type='application/octet-stream',
        )

    def publish(self, name='foto.jpg', size=0, upload_id=ID, **data):
        return self.client.post(reverse('create_post'), {
            'school_class': self.school_class.pk, 'description': 'Neu', 'next': '/gallery',
            'uploads': json.dumps({'id': upload_id, 'name': name, 'size': size}), **data,
        }, **XHR)

    def staged(self):
        return [p for p in Path(self.media_root, 'staging').rglob('*') if p.is_file()]

    def test_chunks_become_the_original_file(self):
        content = photo().read()
        self.assertEqual(self.chunk(0, content[:1000]).json(), {'size': 1000})
        self.assertEqual(self.chunk(1000, content[1000:]).json(), {'size': len(content)})
        response = self.publish('../../böse/Foto 1.jpg', len(content))
        self.assertEqual(response.json(), {'redirect': '/gallery'})
        media = Post.objects.get().media_files.get()
        self.assertEqual(media.media_file.read(), content)
        self.assertEqual(media.media_type, 'photo')
        self.assertRegex(media.media_file.name, r'^photonest/\d{4}/\d\d/\d\d/Foto_1\w*\.jpg$')
        self.assertEqual(self.staged(), [])

    def test_repeated_chunk_after_a_lost_answer_changes_nothing(self):
        self.chunk(0, b'abc')
        self.chunk(3, b'def')
        self.assertEqual(self.chunk(3, b'def').json(), {'size': 6})
        self.assertEqual(self.staged()[0].read_bytes(), b'abcdef')

    def test_gap_is_rejected(self):
        self.assertEqual(self.chunk(5, b'abc').status_code, 409)

    def test_editing_accepts_chunked_files_too(self):
        post, content = self.make_post(), photo().read()
        self.chunk(0, content)
        response = self.client.post(reverse('edit_post', args=[post.pk]), {
            'school_class': self.school_class.pk, 'description': 'x',
            'uploads': json.dumps({'id': self.ID, 'name': 'neu.jpg', 'size': len(content)}),
        }, **XHR)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(post.media_files.count(), 2)

    def test_incomplete_or_foreign_files_are_not_published(self):
        content = photo().read()
        self.chunk(0, content[:-1])
        self.assertIn('nicht vollständig', self.publish(size=len(content)).json()['errors'][0])
        self.client.force_login(self.other)
        self.assertEqual(self.publish(size=len(content) - 1).status_code, 400)
        self.assertFalse(Post.objects.exists())

    def test_files_stay_ready_when_the_form_has_errors(self):
        content = photo().read()
        self.chunk(0, content)
        self.assertEqual(self.publish(size=len(content), description='').status_code, 400)
        self.assertEqual(self.publish(size=len(content)).status_code, 200)

    def test_content_is_checked_as_well(self):
        self.chunk(0, b'kein bild')
        self.assertIn('foto.jpg', self.publish(size=9).json()['errors'][0])

    def test_nonsense_is_rejected(self):
        for upload_id in ('', '../../../etc/passwd', 'A' * 32, 'a' * 31):
            self.assertEqual(self.chunk(0, b'x', upload_id).status_code, 400)
        for offset in ('', '-1', 'x'):
            self.assertEqual(self.chunk(offset, b'x').status_code, 400)
        self.assertEqual(self.chunk(0, b'').status_code, 400)
        self.assertEqual(self.chunk(0, b'x' * (uploads.CHUNK_BYTES + 1)).status_code, 400)
        for entry in ('kein json', '[]', '{}', '{"id": 1, "name": "x", "size": 1}'):
            self.assertEqual(self.publish(uploads=entry).status_code, 400)
        self.client.logout()
        self.assertEqual(self.chunk(0, b'x').status_code, 302)
        self.assertEqual(self.staged(), [])

    @override_settings(MAX_UPLOAD_MB=1)
    def test_limit_counts_all_files_of_a_post(self):
        megabyte = 1024 * 1024
        self.assertEqual(self.chunk(0, b'x' * (megabyte + 1)).status_code, 400)
        entries = []
        for upload_id in ('b' * 32, 'c' * 32):
            content = photo().read().ljust(megabyte * 2 // 3, b'\0')
            self.assertEqual(self.chunk(0, content, upload_id).status_code, 200)
            entries.append(json.dumps({'id': upload_id, 'name': 'a.jpg', 'size': len(content)}))
        self.assertIn('höchstens 1 MB', self.publish(uploads=entries).json()['errors'][0])
        self.assertEqual(self.publish(uploads=entries[:1]).status_code, 200)

    def test_full_disk_is_reported_instead_of_filled_up(self):
        with mock.patch('photonest.uploads.shutil.disk_usage', return_value=mock.Mock(free=10)):
            with self.assertLogs('photonest.uploads', 'ERROR'):
                response = self.chunk(0, b'x')
        self.assertEqual(response.status_code, 507)
        self.assertIn('Speicherplatz', response.json()['errors'][0])

    def test_abandoned_uploads_are_removed(self):
        self.chunk(0, b'alt')
        old = self.staged()[0]
        os.utime(old, (0, 0))
        self.chunk(0, b'neu', 'b' * 32)
        self.assertFalse(old.exists())
        self.assertEqual(len(self.staged()), 1)

    def test_size_label(self):
        labels = [uploads.size_label(n) for n in (200, 1000, 1500, 2000)]
        self.assertEqual(labels, ['200 MB', '1 GB', '1,5 GB', '2 GB'])


class PermissionTests(PhotonestTestCase):
    def test_state_changes_need_post(self):
        post = self.make_post()
        self.client.force_login(self.moderator)
        for name in ('delete_post', 'like_post', 'favor_post', 'report_post', 'release_post', 'duplicate_post'):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name, args=[post.pk])).status_code, 405)
        self.assertTrue(Post.objects.filter(pk=post.pk).exists())

    def test_like_requires_csrf_token(self):
        post = self.make_post(user=self.other)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.student)
        self.assertEqual(client.post(reverse('like_post', args=[post.pk])).status_code, 403)

    def test_only_owner_and_moderator_manage_a_post(self):
        post = self.make_post(user=self.other)
        media = post.media_files.first()
        self.assertEqual(self.client.get(reverse('edit_post', args=[post.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('delete_post', args=[post.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('delete_media', args=[media.pk])).status_code, 403)
        self.client.force_login(self.moderator)
        self.assertEqual(self.client.get(reverse('edit_post', args=[post.pk])).status_code, 200)
        self.assertRedirects(self.client.post(reverse('delete_post', args=[post.pk])), '/gallery')

    def test_moderator_only_views(self):
        post = self.make_post(user=self.other)
        media = post.media_files.first()
        urls = [
            reverse('download_all_post_media', args=[post.pk]),
            reverse('download_single_media', args=[media.pk]),
            reverse('post_versions', args=[post.pk]),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.moderator)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_reported_posts_are_hidden_from_other_students(self):
        post = self.make_post(user=self.other, is_reported=True, description='Geheim')
        self.assertNotContains(self.client.get('/gallery?only_reported=on'), 'Geheim')
        urls = [reverse(name, args=[post.pk]) for name in ('view_post', 'post_detail')]
        for user, status in ((self.student, 404), (self.other, 200), (self.moderator, 200)):
            self.client.force_login(user)
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, status)
        self.assertContains(self.client.get('/gallery?only_reported=on'), 'Geheim')


class MediaAccessTests(PhotonestTestCase):
    def urls(self, post):
        """Adressen von Original und Vorschaubild."""
        media = post.media_files.first()
        self.client.force_login(self.moderator)
        thumbnail = self.client.get(reverse('media_thumbnail', args=[media.pk, 'card'])).url
        self.assertIn('/compressed/', thumbnail)
        return media.media_file.url, thumbnail

    def test_files_need_login(self):
        urls = self.urls(self.make_post())
        self.client.logout()
        for url in urls:
            response = self.client.get(url)
            self.assertRedirects(response, f'/accounts/login/?next={url}')
            self.assertNotIn('X-Accel-Redirect', response)

    def test_nginx_delivers_files_and_only_the_own_browser_caches_them(self):
        for url in self.urls(self.make_post()):
            response = self.client.get(url)
            self.assertEqual(
                response['X-Accel-Redirect'], url.replace('/media/', '/protected-media/', 1)
            )
            self.assertNotIn('Content-Type', response)
            self.assertIn('private', response['Cache-Control'])
            self.assertNotIn('public', response['Cache-Control'])

    def test_special_characters_in_names_stay_encoded(self):
        post = self.make_post(media=0)
        post.media_files.add(Media.objects.create(media_type='photo', media_file='photonest/Ausflug Süd 100%.jpg'))
        response = self.client.get(post.media_files.first().media_file.url)
        self.assertEqual(
            response['X-Accel-Redirect'], '/protected-media/photonest/Ausflug%20S%C3%BCd%20100%25.jpg'
        )

    def test_files_of_reported_posts_are_hidden_from_other_students(self):
        post = self.make_post(user=self.other, is_reported=True)
        media = post.media_files.first()
        urls = [*self.urls(post), reverse('media_thumbnail', args=[media.pk, 'card'])]
        for user, allowed in ((self.student, False), (self.other, True), (self.moderator, True)):
            self.client.force_login(user)
            for url in urls:
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(self.client.get(url).status_code != 404, allowed)

    def test_file_shared_with_a_visible_copy_stays_available(self):
        post = self.make_post(user=self.other)
        post.duplicate()
        post.report(self.moderator, 'Grund')
        self.assertEqual(self.client.get(post.media_files.first().media_file.url).status_code, 200)

    def test_unknown_files_and_traversal_are_not_found(self):
        self.client.force_login(self.moderator)
        for name in ('fehlt.jpg', '../db.sqlite3', '..%2Fmanage.py', 'compressed/v2/fehlt.jpg.640.webp'):
            self.assertEqual(self.client.get(f'/media/{name}').status_code, 404)

    @override_settings(DEBUG=True)
    def test_dev_server_delivers_files_itself(self):
        response = self.client.get(self.make_post().media_files.first().media_file.url)
        self.assertEqual(response['Content-Type'], 'image/jpeg')
        self.assertTrue(b''.join(response.streaming_content))


class PostActionTests(PhotonestTestCase):
    def test_like_toggles_but_not_on_own_post(self):
        url = reverse('like_post', args=[self.make_post(user=self.other).pk])
        self.assertEqual(self.client.post(url).json(), {'active': True, 'count': 1})
        self.assertEqual(self.client.post(url).json(), {'active': False, 'count': 0})
        own = reverse('like_post', args=[self.make_post().pk])
        self.assertEqual(self.client.post(own).json(), {'active': False, 'count': 0})

    def test_report_hides_and_release_restores(self):
        post = self.make_post(user=self.other)
        self.client.post(reverse('report_post', args=[post.pk]), {'reason': 'x' * 220, 'media_number': '1'})
        post.refresh_from_db()
        self.assertTrue(post.is_reported)
        self.assertLessEqual(len(post.reported_for), 255)
        self.assertTrue(post.reported_for.endswith('(Foto/Video Nr. 1)'))
        self.client.force_login(self.moderator)
        self.client.post(reverse('release_post', args=[post.pk]))
        post.refresh_from_db()
        self.assertFalse(post.is_reported)

    def test_deleting_a_duplicate_keeps_the_shared_file(self):
        post = self.make_post()
        self.client.force_login(self.moderator)
        self.client.post(reverse('duplicate_post', args=[post.pk]))
        copy = Post.objects.exclude(pk=post.pk).get()
        path = Path(post.media_files.first().media_file.path)
        self.client.get(reverse('media_thumbnail', args=[post.media_files.first().pk, 'card']))

        with self.captureOnCommitCallbacks(execute=True):
            copy.delete()
        self.assertTrue(path.exists())
        with self.captureOnCommitCallbacks(execute=True):
            post.delete()
        self.assertFalse(path.exists())
        self.assertFalse(list(Path(self.media_root, 'compressed').rglob(f'{path.name}*')))

    def test_last_medium_cannot_be_removed(self):
        post = self.make_post(media=2)
        for _ in range(2):
            self.client.post(reverse('delete_media', args=[post.media_files.first().pk]))
        self.assertEqual(post.media_files.count(), 1)

    def test_zip_contains_all_files_and_survives_missing_ones(self):
        post = self.make_post(media=3)
        Path(post.media_files.last().media_file.path).unlink()
        self.client.force_login(self.moderator)
        response = self.client.get(reverse('download_all_post_media', args=[post.pk]))
        archive = zipfile.ZipFile(io.BytesIO(b''.join(response.streaming_content)))
        self.assertEqual(len(archive.namelist()), 3)  # zwei Fotos und info.txt
        self.assertIn('1 Datei(en) fehlen', archive.read('info.txt').decode())
        post.refresh_from_db()
        self.assertTrue(post.is_used)

    def test_versions_show_readable_values(self):
        post = self.make_post(description='Vorher')
        post.description = 'Nachher'
        post.used_at = timezone.make_aware(datetime(2026, 7, 1, 9, 5))
        post.save()
        self.client.force_login(self.moderator)
        response = self.client.get(reverse('post_versions', args=[post.pk]))
        for text in ('Vorher', 'Nachher', 'Beschreibung', 'Anna Huber', '3AHIT', '1. Juli 2026, 09:05 Uhr'):
            self.assertContains(response, text)


class GalleryTests(PhotonestTestCase):
    @override_settings(PAGINATION_LIMIT=3)
    def test_pages_neither_repeat_nor_skip_posts_with_equal_likes(self):
        expected = {self.make_post(media=0).pk for _ in range(8)}
        seen = []
        page = 1
        while page:
            data = self.client.get(f'/gallery/load-more/?ordering=-_like_count&page={page}').json()
            seen += [int(pk) for pk in re.findall(r'data-post="(\d+)"', data['html'])]
            page = data['next_page']
        self.assertEqual(len(seen), 8)
        self.assertEqual(set(seen), expected)

    def test_search_and_filters(self):
        other_class = SchoolClass.objects.create(class_name='1AFME', color='#FEC210')
        self.make_post(description='Robotik Bewerb')
        self.make_post(user=self.other, description='Sportwoche')
        Post.objects.filter(description='Sportwoche').update(school_class=other_class)
        cases = {
            'q=robotik': 'Robotik Bewerb', 'q=anna+3ahit': 'Robotik Bewerb',
            'department=IT': 'Robotik Bewerb', 'year=1': 'Sportwoche', 'only_mine=on': 'Robotik Bewerb',
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                html = self.client.get(f'/gallery?{query}').content.decode()
                self.assertEqual(html.count('data-post="'), 1)
                self.assertIn(expected, html)


class LiveUpdateTests(PhotonestTestCase):
    def updates(self, **params):
        response = self.client.get(reverse('post_updates'), params)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        data['new'] = [int(pk) for pk in re.findall(r'data-post="(\d+)"', data['html'])]
        return data

    def test_new_posts_match_the_filters_of_the_page(self):
        old = self.make_post(user=self.other)
        for url in ('/', '/gallery'):
            self.assertContains(self.client.get(url), f'data-live-latest="{old.pk}"')
        first, second = self.make_post(user=self.other), self.make_post(description='Robotik')
        hidden = self.make_post(user=self.other, is_reported=True)

        data = self.updates(after=old.pk)
        self.assertEqual(data['new'], [second.pk, first.pk])
        self.assertEqual((data['latest'], data['total']), (hidden.pk, 3))
        self.assertEqual(self.updates(after=old.pk, q='robotik')['new'], [second.pk])
        self.assertEqual(self.updates(after=hidden.pk)['new'], [])
        self.assertEqual(self.updates()['new'], [])

    def test_only_newest_first_receives_new_posts(self):
        self.make_post()
        self.assertContains(self.client.get('/gallery?ordering=-uploaded_at'), 'data-live-latest')
        self.assertNotContains(self.client.get('/gallery?ordering=-_like_count'), 'data-live-latest')

    def test_reactions_and_missing_posts(self):
        liked, reported, deleted = (self.make_post(user=self.other) for _ in range(3))
        ids = f'{liked.pk}.{reported.pk}.{deleted.pk}'
        liked.likes.set([self.student, self.moderator])
        reported.report(self.student, 'Grund')
        deleted.delete()
        self.assertEqual(self.updates(ids=ids)['posts'], {str(liked.pk): [2, True, False]})

        self.client.force_login(self.moderator)
        liked.favorites.add(self.moderator)
        self.assertEqual(self.updates(ids=ids)['posts'], {
            str(liked.pk): [2, True, True], str(reported.pk): [0, False, False],
        })

    @override_settings(PAGINATION_LIMIT=2)
    def test_too_many_new_posts_ask_for_a_reload(self):
        old = self.make_post(media=0)
        for _ in range(3):
            self.make_post(media=0)
        data = self.updates(after=old.pk)
        self.assertEqual((data['too_many'], data['html']), (True, ''))

    def test_strange_input_and_login(self):
        self.assertEqual(self.updates(after='-1', ids="1' OR 1=1..99999999999999999999")['new'], [])
        self.client.logout()
        self.assertEqual(self.client.get(reverse('post_updates')).status_code, 302)

    def test_query_count_does_not_grow_with_posts(self):
        def count():
            with CaptureQueriesContext(connection) as queries:
                self.updates(after=0, ids='.'.join(map(str, Post.objects.values_list('pk', flat=True))))
            return len(queries) - 1
        self.make_post(media=2)
        self.updates()
        few = count()
        for _ in range(6):
            self.make_post(media=2)
        self.assertEqual(count(), few)


class StatsTests(PhotonestTestCase):
    def test_counts_are_not_multiplied_by_likes(self):
        first, second = self.make_post(is_used=True), self.make_post()
        first.likes.set([self.other, self.moderator])
        second.likes.set([self.other])
        user = stats.user_ranking().get(pk=self.student.pk)
        self.assertEqual((user.uploads_count, user.likes_received, user.uses_count), (2, 3, 1))
        # Dieselbe Person darf mehrere Posts liken, jeder Like zählt
        row = stats.class_ranking().get(pk=self.school_class.pk)
        self.assertEqual((row.total_uploads, row.total_likes, row.total_uses), (2, 3, 1))

    def test_every_class_only_counts_its_own_likes(self):
        other_class = SchoolClass.objects.create(class_name='1AFME', color='#FEC210')
        self.make_post(media=0).likes.set([self.other])
        for _ in range(2):  # dieselben Personen liken zwei Posts: vier Likes, nicht zwei
            post = self.make_post(media=0)
            Post.objects.filter(pk=post.pk).update(school_class=other_class)
            post.likes.set([self.other, self.moderator])
        response = self.client.get('/dashboard?tab=classes')
        self.assertEqual(
            [(row.class_name, row.total_likes) for row in response.context['rows']],
            [('1AFME', 4), ('3AHIT', 1)],
        )

    def test_class_ranking_only_covers_current_school_year(self):
        start, _ = stats.school_year()
        self.make_post(uploaded_at=start - timedelta(seconds=1))
        self.make_post(uploaded_at=start)
        self.assertEqual(stats.class_ranking().get(pk=self.school_class.pk).total_uploads, 1)

    def test_school_year_includes_the_last_day_of_august(self):
        start, end = stats.school_year(date(2026, 8, 31))
        last_evening = timezone.make_aware(datetime(2026, 8, 31, 22))
        self.assertTrue(start <= last_evening < end)
        self.assertEqual(stats.school_year(date(2026, 9, 1))[0], end)

    @override_settings(BRONZE_MEDAL_LIMIT=1, SILVER_MEDAL_LIMIT=3, GOLD_MEDAL_LIMIT=5)
    def test_medal_progress(self):
        self.make_post(media=0)
        uploads = stats.medal_progress(stats.user_ranking().get(pk=self.student.pk))[0]
        self.assertEqual([tier['reached'] for tier in uploads['tiers']], [True, False, False])
        self.assertEqual((uploads['next']['label'], uploads['missing'], uploads['percent']), ('Silber', 2, 33))


class ThumbnailTests(PhotonestTestCase):
    def thumbnail(self, file, size='card'):
        media = Media.objects.create(media_file=file, media_type='photo')
        self.make_post(media=0).media_files.add(media)
        response = self.client.get(reverse('media_thumbnail', args=[media.pk, size]))
        self.assertEqual(response.status_code, 302)
        return media, response.url

    def open(self, url):
        return Image.open(Path(self.media_root) / url.removeprefix('/media/'))

    def test_is_created_once_and_then_linked_directly(self):
        post = self.make_post()
        media = post.media_files.first()
        view_url = reverse('media_thumbnail', args=[media.pk, 'card'])
        self.assertContains(self.client.get('/gallery'), view_url)
        file_url = self.client.get(view_url).url
        self.assertEqual(max(self.open(file_url).size), 640)
        self.assertContains(self.client.get('/gallery'), file_url)
        self.assertNotContains(self.client.get('/gallery'), view_url)

    def test_applies_exif_rotation(self):
        exif = Image.Exif()
        exif[274] = 6  # um 90° gedreht aufgenommen
        _, url = self.thumbnail(photo(size=(1200, 600), exif=exif))
        self.assertEqual(self.open(url).size, (320, 640))

    def test_keeps_transparency(self):
        _, url = self.thumbnail(photo('logo.png', image_format='PNG', mode='RGBA'))
        self.assertEqual(self.open(url).mode, 'RGBA')

    def test_broken_file_falls_back_to_original(self):
        with self.assertLogs('photonest.thumbnails', 'WARNING'):
            media, url = self.thumbnail(SimpleUploadedFile('kaputt.jpg', b'kein bild'))
        self.assertEqual(url, media.media_file.url)
        self.assertFalse(list(Path(self.media_root).rglob('*.tmp')))

    def test_unknown_size_is_not_found(self):
        media = self.make_post().media_files.first()
        self.assertEqual(self.client.get(f'/medias/{media.pk}/thumbnail/riesig/').status_code, 404)


class ContrastTests(TestCase):
    def test_text_stays_readable_on_class_colors(self):
        self.assertEqual(contrast_color('#015AAA'), '#ffffff')
        self.assertEqual(contrast_color('#FEC210'), '#000000')
        self.assertEqual(contrast_color('kaputt'), '#000000')
