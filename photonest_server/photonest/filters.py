import django_filters
from django import forms
from django.db.models import Q

from .models import Post, SchoolClass
from .permissions import is_moderator


def extract_year(class_name: str):
    """Gibt die erste Ziffer als Jahrgang zurück."""
    return class_name[0] if class_name and class_name[0].isdigit() else None


def extract_department(class_name: str):
    """
    Extrahiert die Abteilung ohne das führende 'H'.

    Beispiele: 1AHIT → IT, 1BHWIM → WIM, 3AHET → ET, 1AFME → FME
    """
    rest = (class_name or "")[2:].upper()
    return rest.removeprefix('H')


def checkbox_filter(label, method):
    return django_filters.BooleanFilter(label=label, method=method, widget=forms.CheckboxInput)


class PostFilter(django_filters.FilterSet):
    q = django_filters.CharFilter(label='Suche', method='filter_search')
    school_class = django_filters.ModelChoiceFilter(
        queryset=SchoolClass.objects.all(), label='Klasse', empty_label='Alle Klassen'
    )
    department = django_filters.ChoiceFilter(
        label='Abteilung', method='filter_department', empty_label='Alle Abteilungen'
    )
    year = django_filters.ChoiceFilter(
        label='Jahrgang', method='filter_year', empty_label='Alle Jahrgänge'
    )
    only_mine = checkbox_filter('Meine Beiträge', 'filter_mine')
    only_liked = checkbox_filter('Von mir geliked', 'filter_liked')
    only_favorites = checkbox_filter('Meine Favoriten', 'filter_favorites')
    is_used = checkbox_filter('Bereits verwendet', 'filter_is_used')
    only_reported = checkbox_filter('Gemeldet', 'filter_is_reported')

    ordering = django_filters.OrderingFilter(
        choices=[
            ('-uploaded_at', 'Neueste zuerst'),
            ('uploaded_at', 'Älteste zuerst'),
            ('-_like_count', 'Beliebteste zuerst'),
            ('_like_count', 'Am wenigsten beliebt'),
        ],
        fields={
            'uploaded_at': 'uploaded_at',
            '_like_count': '_like_count',
        },
        label='Sortierung',
        empty_label=None,
    )

    MODERATOR_FILTERS = ('only_favorites', 'is_used', 'only_reported')

    class Meta:
        model = Post
        fields = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Gemeldete Posts sehen nur Moderator:innen – auch bei händisch gebauter URL
        if not is_moderator(self.request.user):
            for name in self.MODERATOR_FILTERS:
                del self.filters[name]
            self.queryset = self.queryset.visible()

        # Nur anbieten, was es laut Klassenliste wirklich gibt
        class_names = list(SchoolClass.objects.values_list('class_name', flat=True))
        for name, extract in (('year', extract_year), ('department', extract_department)):
            values = sorted({value for value in map(extract, class_names) if value})
            self.filters[name].extra['choices'] = [(value, value) for value in values]

    def filter_search(self, queryset, name, value):
        for word in value.split():
            queryset = queryset.filter(
                Q(description__icontains=word)
                | Q(school_class__class_name__icontains=word)
                | Q(user__username__icontains=word)
                | Q(user__first_name__icontains=word)
                | Q(user__last_name__icontains=word)
            )
        return queryset

    def filter_department(self, queryset, name, value):
        return queryset.filter(school_class__class_name__iendswith=value)

    def filter_year(self, queryset, name, value):
        return queryset.filter(school_class__class_name__startswith=value)

    def filter_mine(self, queryset, name, value):
        return queryset.filter(user=self.request.user) if value else queryset

    def filter_liked(self, queryset, name, value):
        return queryset.filter(likes=self.request.user) if value else queryset

    def filter_favorites(self, queryset, name, value):
        return queryset.filter(favorites=self.request.user) if value else queryset

    def filter_is_used(self, queryset, name, value):
        return queryset.filter(is_used=True) if value else queryset

    def filter_is_reported(self, queryset, name, value):
        return queryset.filter(is_reported=bool(value))
