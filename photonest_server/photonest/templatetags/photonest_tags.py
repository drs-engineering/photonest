from django import template
from django.templatetags.static import static
from django.utils.html import format_html

from photonest import permissions, thumbnails
from photonest.stats import medal_tiers

register = template.Library()


@register.simple_tag
def icon(name, css_class='size-5'):
    """Icon aus static/photonest/icons.svg, z. B. {% icon "heart" "size-6" %}."""
    return format_html(
        '<svg class="icon {}" aria-hidden="true" focusable="false"><use href="{}#{}"></use></svg>',
        css_class, static('photonest/icons.svg'), name,
    )


@register.simple_tag
def thumbnail(media, size='card'):
    return thumbnails.thumbnail_url(media, size)


@register.simple_tag
def can_manage(user, post):
    return permissions.can_manage(user, post)


@register.filter
def contrast_color(hex_color):
    """Schwarz oder Weiß – je nachdem, was auf der Klassenfarbe besser lesbar ist."""
    try:
        r, g, b = (int(hex_color.lstrip('#')[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except (AttributeError, ValueError):
        return '#000000'

    def linear(channel):
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)
    return '#000000' if luminance > 0.179 else '#ffffff'


@register.filter
def display_name(user):
    return user.get_full_name() or user.get_username()


@register.filter
def initials(user):
    """Initialen aus Vor- und Nachname, sonst aus einem Benutzernamen wie max.muster."""
    parts = [user.first_name, user.last_name]
    if not all(parts):
        parts = [p for p in user.get_username().split('.') if p]
    letters = ''.join(p[0] for p in parts[:2]) if len(parts) > 1 else user.get_username()[:2]
    return letters.upper()


@register.simple_tag
def medals(user):
    """Höchste erreichte Medaille je Kategorie, für die Rangliste im Dashboard."""
    earned = []
    for key, label, count in (
        ('likes', 'Likes', user.likes_received),
        ('uploads', 'Uploads', user.uploads_count),
        ('used', 'Verwendungen', user.uses_count),
    ):
        for tier, name, limit in medal_tiers():
            if count >= limit:
                earned.append({
                    'title': f'{name} für {label}',
                    'image': f'photonest/images/medals/medal-{tier}-{key}.svg',
                })
                break
    return earned


@register.simple_tag(takes_context=True)
def sort_url(context, param, field, current):
    """Link für einen Spaltenkopf: absteigend zuerst, nochmals klicken dreht um."""
    first = field if field in ('username', 'class_name') else f'-{field}'
    query = context['request'].GET.copy()
    query[param] = (field if current.startswith('-') else f'-{field}') if current.lstrip('-') == field else first
    return f'?{query.urlencode()}'
