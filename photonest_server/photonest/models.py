from django.db import models, transaction
from django.db.models import Count, Exists, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.contrib.auth.models import User
from django.utils import timezone
from colorfield.fields import ColorField
from photonest.thumbnails import delete_thumbnails
from photonest.utils import duplicate_instance
from auditlog.registry import auditlog

class SchoolClass(models.Model):
    class_name = models.CharField(max_length=10, unique=True, verbose_name="Klassenname")
    color = ColorField(samples=[
        ("#015AAA", "blue"), ("#EE3D3C", "red"), ("#FEC210", "yellow"),
        ("#F7931D", "orange"), ("#8BC63E", "green"),
    ])
    
    class Meta:
        verbose_name = "Schulklasse"
        verbose_name_plural = "Schulklassen"
        ordering = ['class_name']
    
    def __str__(self):
        return self.class_name

class Media(models.Model):
    MEDIA_TYPE_CHOICES = [('photo', 'Foto'), ('video', 'Video')]
    
    media_file = models.FileField(upload_to='photonest/%Y/%m/%d/', db_index=True)
    media_type = models.CharField(max_length=5, choices=MEDIA_TYPE_CHOICES)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'id']
    
    def __str__(self):
        return f"{self.get_media_type_display()} #{self.order}"

    def delete(self, *args, **kwargs):
        """Löscht auch die Datei – außer ein duplizierter Post verwendet sie noch."""
        name, storage = self.media_file.name, self.media_file.storage
        result = super().delete(*args, **kwargs)

        def remove_file():
            if name and not Media.objects.filter(media_file=name).exists():
                storage.delete(name)
                delete_thumbnails(name)

        transaction.on_commit(remove_file)
        return result


class PostQuerySet(models.QuerySet):
    def visible(self):
        return self.filter(is_reported=False)

    def with_like_count(self):
        likes = (
            Post.likes.through.objects.filter(post=OuterRef('pk'))
            .order_by().values('post').annotate(total=Count('pk')).values('total')
        )
        return self.annotate(_like_count=Coalesce(Subquery(likes), 0))

    def with_reactions(self, user):
        """Zahl der Likes und ob die Person selbst den Post geliked oder gemerkt hat."""
        return self.with_like_count().annotate(
            is_liked=Exists(Post.likes.through.objects.filter(post=OuterRef('pk'), user=user)),
            is_favored=Exists(Post.favorites.through.objects.filter(post=OuterRef('pk'), user=user)),
        )

    def for_display(self, user):
        """Lädt alles, was eine Post-Karte braucht, mit einer festen Zahl an Abfragen."""
        return (
            self.with_reactions(user)
            .select_related('user', 'school_class')
            .prefetch_related('media_files')
        )


class Post(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='posts')
    media_files = models.ManyToManyField(Media, related_name='posts')
    likes = models.ManyToManyField(User, related_name='liked_posts', blank=True)
    favorites = models.ManyToManyField(User, related_name='favorite_posts', blank=True)
    school_class = models.ForeignKey(SchoolClass, on_delete=models.PROTECT, related_name='posts')
    description = models.TextField(max_length=500, blank=False)
    uploaded_at = models.DateTimeField(default=timezone.now)
    is_used = models.BooleanField(default=False)
    used_in = models.CharField(max_length=100, blank=True, null=True)
    used_at = models.DateTimeField(blank=True, null=True)
    used_from = models.ManyToManyField(User, related_name='used_posts', blank=True)
    is_reported = models.BooleanField(default=False)
    reported_from = models.ManyToManyField(User, related_name='reported_posts', blank=True)
    reported_at = models.DateTimeField(blank=True, null=True)
    reported_for = models.CharField(max_length=255, blank=True, null=True)

    objects = PostQuerySet.as_manager()

    @property
    def like_count(self):
        annotated = self.__dict__.get('_like_count')
        return self.likes.count() if annotated is None else annotated

    @property
    def media_count(self):
        return len(self.media_files.all())
    
    def mark_as_used(self, used_from, used_in=None):
        self.is_used = True
        self.used_at = timezone.now()
        self.used_from.add(used_from)
        if used_in:
            self.used_in = used_in
        self.save()
    
    def report(self, user, reported_for):
        self.is_reported = True
        self.reported_at = timezone.now()
        self.reported_from.add(user)
        self.reported_for = reported_for
        self.save()
    
    def release(self):
        self.is_reported = False
        self.reported_from.clear()
        self.save()

    @transaction.atomic
    def duplicate(self):
        new_post = duplicate_instance(self, exclude_fields=[
            'media_files', 'likes', 'favorites', 'used_from', 'reported_from'
        ])

        for media in self.media_files.all():
            new_media = duplicate_instance(media)
            new_post.media_files.add(new_media)

        new_post.save()
        return new_post

    @transaction.atomic
    def delete(self, *args, **kwargs):
        for media in self.media_files.all():
            if media.posts.count() == 1:
                media.delete()
        return super().delete(*args, **kwargs)

    class Meta:
        verbose_name = "Post"
        verbose_name_plural = "Posts"
        ordering = ['-uploaded_at']
        permissions = [
            ("favor_post", "Can favor a post"),
        ]
        indexes = [
            models.Index(fields=['is_reported', '-uploaded_at'], name='post_reported_uploaded_idx'),
        ]
    
    def __str__(self):
        return f"Post #{self.id} von {self.user.username}"


auditlog.register(
    Post,
    exclude_fields=[
        'likes', 
        'favorites', 
    ],
    m2m_fields={'used_from', 'reported_from', 'media_files'}
)
auditlog.register(Media)
