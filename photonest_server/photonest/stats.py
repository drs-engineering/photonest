"""Auswertungen für Dashboard und Profil.

Jede Kennzahl ist eine eigene Unterabfrage. Mehrere Count() über denselben Join
würden sich gegenseitig vervielfachen (jeder Upload zählte einmal pro Like).
"""
from datetime import datetime

from django.conf import settings
from django.contrib.auth.models import User
from django.db.models import Count, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import Post, SchoolClass


def _count(queryset, group_by):
    counts = queryset.order_by().values(group_by).annotate(total=Count('pk')).values('total')
    return Coalesce(Subquery(counts, output_field=IntegerField()), 0)


def user_ranking():
    posts = Post.objects.filter(user=OuterRef('pk'))
    likes = Post.likes.through.objects.filter(post__user=OuterRef('pk'))
    return User.objects.annotate(
        uploads_count=_count(posts, 'user'),
        likes_received=_count(likes, 'post__user'),
        uses_count=_count(posts.filter(is_used=True), 'user'),
    )


def school_year(today=None):
    """Beginn und Ende (exklusiv) des laufenden Schuljahres."""
    today = today or timezone.localdate()
    start = today.year if today.month >= 9 else today.year - 1
    return (
        timezone.make_aware(datetime(start, 9, 1)),
        timezone.make_aware(datetime(start + 1, 9, 1)),
    )


def class_ranking():
    start, end = school_year()
    posts = Post.objects.filter(
        school_class=OuterRef('pk'), uploaded_at__gte=start, uploaded_at__lt=end
    )
    likes = Post.likes.through.objects.filter(
        Q(post__uploaded_at__gte=start) & Q(post__uploaded_at__lt=end),
        post__school_class=OuterRef('pk'),
    )
    return SchoolClass.objects.annotate(
        total_uploads=_count(posts, 'school_class'),
        total_likes=_count(likes, 'post__school_class'),
        total_uses=_count(posts.filter(is_used=True), 'school_class'),
    )


def medal_tiers():
    return [
        ('gold', 'Gold', settings.GOLD_MEDAL_LIMIT),
        ('silver', 'Silber', settings.SILVER_MEDAL_LIMIT),
        ('bronze', 'Bronze', settings.BRONZE_MEDAL_LIMIT),
    ]


def medal_progress(user):
    """Medaillen eines (mit user_ranking() geladenen) Benutzers samt nächstem Ziel."""
    categories = [
        ('uploads', 'Uploads', 'upload', user.uploads_count),
        ('likes', 'Likes', 'heart', user.likes_received),
        ('used', 'Verwendungen', 'megaphone', user.uses_count),
    ]
    result = []
    for key, label, icon, count in categories:
        tiers = [
            {
                'label': name,
                'limit': limit,
                'reached': count >= limit,
                'image': f'photonest/images/medals/medal-{tier}-{key}.svg',
            }
            for tier, name, limit in reversed(medal_tiers())
        ]
        upcoming = next((t for t in tiers if not t['reached']), None)
        result.append({
            'label': label,
            'icon': icon,
            'count': count,
            'tiers': tiers,
            'next': upcoming,
            'missing': upcoming['limit'] - count if upcoming else 0,
            'percent': min(100, round(count * 100 / upcoming['limit'])) if upcoming else 100,
        })
    return result
