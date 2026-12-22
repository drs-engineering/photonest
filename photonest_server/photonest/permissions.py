from .models import Post


def is_moderator(user):
    """Social-Media-Verantwortliche und Admins (Superuser haben jedes Recht)."""
    return user.has_perm('photonest.favor_post')


def can_manage(user, post):
    """Darf den Post bearbeiten und löschen."""
    return user == post.user or is_moderator(user)


def can_view_file(user, name):
    """Darf die Datei sehen, wenn sie zu einem Post gehört, den die Person sehen darf."""
    posts = list(
        Post.objects.filter(media_files__media_file=name).values_list('is_reported', 'user_id')
    )
    if any(not is_reported or user_id == user.pk for is_reported, user_id in posts):
        return True
    return bool(posts) and is_moderator(user)
