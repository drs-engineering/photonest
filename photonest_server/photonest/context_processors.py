from django.conf import settings

from .models import Post
from .permissions import is_moderator
from .uploads import size_label


def photonest(request):
    """Werte, die das Grundlayout auf jeder Seite braucht."""
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return {}

    moderator = is_moderator(user)
    return {
        'is_moderator': moderator,
        'reported_post_count': Post.objects.filter(is_reported=True).count() if moderator else 0,
        'max_files': settings.MAX_MEDIA_PER_POST,
        'max_upload_mb': settings.MAX_UPLOAD_MB,
        'max_upload_label': size_label(settings.MAX_UPLOAD_MB),
    }
