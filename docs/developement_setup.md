# PhotoNest entwickeln

## Schnellstart mit Docker

Startet den Dev-Server mit Demo-Beiträgen. MySQL, Nginx und LDAP werden nicht gebraucht.

```bash
docker compose -f docker-compose.dev.yaml up --build
```

Danach <http://localhost:8000> öffnen. Das Passwort ist immer `demo`:

| Benutzer | Rolle |
| --- | --- |
| `anna.huber` | Schülerin |
| `maria.mayer` | Social-Media-Verantwortliche |
| `admin` | Administrator, auch für <http://localhost:8000/admin/> |

## Ohne Docker

Voraussetzungen: Python 3.12 oder neuer, Node.js 20 oder neuer und die Header für LDAP und MySQL
(Debian/Ubuntu: `libldap2-dev libsasl2-dev default-libmysqlclient-dev pkg-config`).

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cd photonest_server
echo "DJANGO_DEBUG=True" > .env

npm --prefix theme/static_src ci
npm --prefix theme/static_src run build

python manage.py migrate
python manage.py seed_demo
python manage.py runserver
```

Mit `DJANGO_DEBUG=True` verwendet PhotoNest eine SQLite-Datei statt MySQL. Während der Arbeit am
Design baut `npm --prefix theme/static_src run dev` das CSS bei jeder Änderung neu.

## Tests

```bash
cd photonest_server
python manage.py test
```

## Wo liegt was?

Alle Pfade ab `photonest_server/`:

| Thema | Datei |
| --- | --- |
| Farben, Schrift, eigene Klassen | `theme/static_src/src/styles.css` |
| Verhalten im Browser | `photonest/static/photonest/js/app.js` |
| Icons | `photonest/static/photonest/icons.svg`, im Template `{% icon "heart" "size-5" %}` |
| Medaillen | `photonest/static/photonest/images/medals/` |
| Vorschaubilder | `photonest/thumbnails.py` |
| Wer welche Datei sehen darf | `photonest/permissions.py`, ausgeliefert über `/protected-media/` in `nginx.conf` |
| Ranglisten und Medaillen-Fortschritt | `photonest/stats.py` |

Neue Icons gibt es auf [lucide.dev](https://lucide.dev). Den Inhalt des SVG als neues `<symbol>` in
`icons.svg` einfügen. Ein Test schlägt fehl, wenn ein Template ein Icon verwendet, das dort fehlt.
