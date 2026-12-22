def is_moderator(user):
    """Social-Media-Verantwortliche und Admins (Superuser haben jedes Recht)."""
    return user.has_perm('photonest.favor_post')


def can_manage(user, post):
    """Darf den Post bearbeiten und löschen."""
    return user == post.user or is_moderator(user)
