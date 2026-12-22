# CSS bauen. Node.js wird nur hier gebraucht und landet nicht im fertigen Image.
FROM node:22-slim AS css
WORKDIR /app/theme/static_src
COPY photonest_server/theme/static_src/package.json photonest_server/theme/static_src/package-lock.json ./
RUN npm ci --no-audit --no-fund
# Tailwind durchsucht Templates, Template-Tags und JavaScript nach verwendeten Klassen
COPY photonest_server /app
RUN npm run build


# Basis-Image
FROM python:3.12

#Dependecies
RUN apt-get update && \
    apt-get install -y \
        curl \
        libldap2-dev \
        libmagic1 \
        libsasl2-dev \
        gcc \
        python3-dev && \
    rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1

# Arbeitsverzeichnis setzen
WORKDIR /app

# Abhängigkeiten installieren
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Projektdateien kopieren
COPY ./photonest_server .

COPY --from=css /app/theme/static/css/dist theme/static/css/dist

ENV ALLOWED_HOSTS=*
ENV BRONZE_MEDAL_LIMIT=1
ENV SILVER_MEDAL_LIMIT=1
ENV GOLD_MEDAL_LIMIT=1
# Collect static files
RUN python manage.py collectstatic --noinput

# Expose Port
EXPOSE 80

# Start Gunicorn (Worker, Threads und Timeouts stehen in gunicorn.conf.py)
CMD ["gunicorn", "--bind", "0.0.0.0:80", "photonest_server.wsgi:application"]
