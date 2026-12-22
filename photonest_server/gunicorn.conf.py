"""Wird von Gunicorn automatisch geladen (liegt im Arbeitsverzeichnis /app)."""
import os

# Mehrere Prozesse mit Threads: ein Upload oder ZIP-Download blockiert nicht mehr alle anderen
workers = int(os.getenv('GUNICORN_WORKERS', '3'))
worker_class = 'gthread'
threads = int(os.getenv('GUNICORN_THREADS', '4'))
timeout = 120
keepalive = 5

# Prozesse regelmäßig erneuern, damit der Speicherverbrauch nicht schleichend wächst
max_requests = 1000
max_requests_jitter = 100

# Heartbeat im RAM – auf langsamen Platten würden Worker sonst grundlos neu gestartet
worker_tmp_dir = '/dev/shm'
