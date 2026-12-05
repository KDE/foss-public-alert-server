<!--
# SPDX-FileCopyrightText: Nucleus <nucleus-ffm@posteo.de>
# SPDX-License-Identifier: AGPL-3.0-or-later
-->

# FOSS Public Alert Server

The FOSS Public Alert Server lets clients receive push notifications via [UnifiedPush](https://unifiedpush.org/) about emergency and weather alerts worldwide.

This is made possible thanks to [OASIS' Common Alerting Protocol (CAP)](https://docs.oasis-open.org/emergency/cap/v1.2/CAP-v1.2.html).
CAP alerts are used for a wide variety of emergencies. From alerts about extreme weather to alerts about contaminated drinking water to pandemics.

Our server aggregates hundreds of CAP Feeds published by alerting authorities worldwide. When finished, this server can be used with clients like [FOSS Warn](https://github.com/nucleus-ffm/foss_warn) and [KDE's alert integration](https://invent.kde.org/utilities/kpublicalerts) (still beta).

We have three main motivations. Firstly, we want to offer an easy-to-use alternative to proprietary emergency apps to allow privacy- and freedom-focused people to receive emergency alerts. Secondly, we want to enable other developers to implement clients for different devices like desktop PCs, smart speakers, and Linux smartphones, and last but not least, we want to make traveling easier. While traveling, no one wants to search for and install the local emergency app to receive emergency alerts in this country. With our solution, there is one app for the world.
 
This project aims to expand the existing and already used alerting infrastructure and is not a replacement for any part of it. Stay informed and safe!

*a project in collaboration with KDE and the FOSS Warn Team*

This project is still in development and not yet ready for production!

## Funding
*2024-10 until 2025-10*

> This project was funded through the [NGI0 Core Fund](https://nlnet.nl/core), a fund established by [NLnet](https://nlnet.nl/) with financial support from the European Commission's [Next Generation Internet](https://ngi.eu/) program, under the aegis of [DG Communications Networks, Content and Technology](https://commission.europa.eu/about-european-commission/departments-and-executive-agencies/communications-networks-content-and-technology_en) under grant agreement [No. 101092990](https://cordis.europa.eu/project/id/101092990).

<img src="https://nlnet.nl/logo/banner.svg" width=160>
&nbsp;&nbsp;
<img src="https://nlnet.nl/image/logos/NGI0Core_tag.svg" width=160>

## Server setup

The server consists of three parts:
* An off-the-shelf [PostGIS](https://postgis.net/) database server.
* The AlertHandler, which retrieves the alert sources and stores the alerts in the database
Stores alerts in the database and provides endpoints for retrieving alerts
* the SubscriptionHandler, with which you can register for an area to receive push notifications
* A celery worker who calls up the alert-fetching at regular intervals

### Getting started

#### Development version
Starting the development version of Django requires some preliminary work. We recommend using the 
Provided Docker Compose file for starting the required RabbitMQ and PostGIS services. 

To get started with the project, install [UV](https://docs.astral.sh/uv/), a fast and performant Python package manager.

```bash
# clone or download the repository
git clone https://invent.kde.org/webapps/foss-public-alert-server.git

# change the directory
cd foss-public-alert-server/dev-compose

# this requires having Docker installed
docker compose up -d # this might require sudo depending on your installation

# for stopping the containers run
docker compose down
```
To execute the Django project, you first need to install some dependencies. The following Linux packages are required:

**Fedora**
- libpq-devel
- python3-devel

```bash
# install these packages with
sudo dnf install libpq-devel python3-devel
```

**Debian/ubuntu**
- pg_config
- python-dev

```bash
# install these packages with
sudo apt install pg_config python-dev
```

With these packages installed and RabbitMQ and PostGIS running, you can start Django with 

```bash
# create directory for Prometheus metrics
mkdir -p /tmp/fpas-metrics
export PROMETHEUS_MULTIPROC_DIR=/tmp/fpas-metrics

export DJANGO_DEBUG=True # in case you want to activate the debug mode of Django

uv sync # only needed on first start or if the dependencies changed.
uv run manage.py collectstatic
uv run manage.py migrate
uv run manage.py runserver 8000

# at the first start, you must create a super user
uv run manage.py createsuperuser

# start celery worker for alert parsing
uv run celery -A foss_public_alert_server worker --loglevel=INFO -n alerts --concurrency 3

# start celery worker for sending push notifications
uv run celery -A foss_public_alert_server worker  --loglevel=INFO -Q push_notifications -n notifications --concurrency 1

# if you have Flower installed, you can start the Celery monitoring tool with
uv run celery -A foss_public_alert_server flower --port=5556
# You can now visit the flower under http://localhost:5556

# start celery beat
uv run celery -A foss_public_alert_server beat -l INFO --scheduler django_celery_beat.schedulers:DatabaseScheduler
```


Check out the official [celery manual](https://docs.celeryq.dev/en/stable/django/first-steps-with-django.html)


This should install and build everything and should launch the Django application on http://localhost:8000


#### Development version with Docker quick start version
This repo contains a Docker Compose file that you can quickly start by:

```bash
# clone or download the repository
git clone https://invent.kde.org/webapps/foss-public-alert-server.git

# change the directory
cd foss-public-alert-server/compose 
# make sure the Docker daemon

# configure the required values (POSTGRES_PASSWORD; see .env.example)
cp .env.example .env

# start the Docker container in the background
# (pulls the published image by default; see below to build from source)
docker compose up -d

# wait until the container is up, then create a Django admin account
docker exec -it foss-public-alert-server-aggregator-1 uv run --no-sync --no-cache manage.py createsuperuser

# after that, you should be able to visit the admin page
# via http://localhost:8000/admin
```

To build the image from the local source tree instead of pulling the published
image, build it first and point `FPAS_IMAGE` at it:

```bash
docker build -t foss-public-alert-server:local ../foss_public_alert_server
FPAS_IMAGE=foss-public-alert-server:local docker compose up -d
```

#### Manual setup

**PostGIS setup**
No special configuration is required, but there needs to be an empty database
and, depending on your setup, a corresponding database user.

The aggregator service needs to be configured to find your PostGIS database. This
can be done in or via environment variables.
* `POSTGRES_HOST`: IP address or host name of the PostGIS server
* `POSTGRES_DATABASE`: name of the PostGIS database
* `POSTGRES_USER`: name of the user on the PostGIS database
* `POSTGRES_PASSWORD`: password for connecting to the PostGIS database

The aggregator service is started as follows for local development:


#### Production deployment
The `compose/` directory contains a production-ready Docker Compose setup.
Required secrets (Django `SECRET_KEY` and the WebPush VAPID key pair) are
generated automatically on first start and persisted in the `app-secrets`
volume, so a fresh deployment needs no manual key handling.

**Quick start (Docker):**
```bash
# clone or download the repository
git clone https://invent.kde.org/webapps/foss-public-alert-server.git
cd foss-public-alert-server/compose

# configure the required values (see below)
cp .env.example .env
$EDITOR .env

# start the whole stack in the background
docker compose up -d
```

**Quick start (Podman):**
```bash
git clone https://invent.kde.org/webapps/foss-public-alert-server.git
cd foss-public-alert-server/compose
cp .env.example .env
$EDITOR .env
podman compose up -d   # requires podman-compose
```

The only required value is `POSTGRES_PASSWORD`, generate a strong one with
`openssl rand -base64 24`. Everything else has sane defaults. The Django admin
interface is then available on `http://localhost:8000/admin`. Create an admin
account on first start with:

```bash
docker exec -it foss-public-alert-server-aggregator-1 uv run --no-sync --no-cache manage.py createsuperuser
```

For a public deployment, point your firewall/reverse proxy at port 8000 and
set `ALLOWED_HOSTS` in `.env` to your host name. The Prometheus metrics,
Grafana dashboard and the map tile services run alongside the application but
are only exposed on `127.0.0.1`.

**Secrets / keys:**
- Django `SECRET_KEY`: generated on first start and stored in the
  `app-secrets` volume. To rotate, set `DJANGO_SECRET_KEY` in `.env` (or
  delete the `app-secrets` volume – note that this also regenerates the VAPID
  keys, so existing WebPush subscriptions would have to register again).
- WebPush VAPID key pair (`WEB_PUSH_CONFIG_PRIVATE_KEY`/`_PUBLIC_KEY`):
  generated on first start as well. To use your own pair, set both variables
  in `.env` (they belong together!). If you rotate the keys later, keep the
  old pair as `WEB_PUSH_CONFIG_LEGACY_*_KEYS` in `settings.py` until all
  clients have updated.
- `POSTGRES_PASSWORD`: set in `.env`; used by both the database and the
  applications.

Generate a VAPID key pair manually with
`cd foss_public_alert_server && uv run python tools/generate_vapid_keys.py`.

On first start, the generated secrets are announced in the container log with
their location, a short SHA-256 fingerprint and the (non-secret) VAPID public
key. To also print the full secret values **once** at creation (so you can back
them up), set `FPAS_SHOW_SECRETS_ON_CREATE=True` in `.env` – only do this while
watching the first start, since logs may be retained. You can always retrieve
the keys later with `docker exec <container> cat /app/secrets/<file>`.

**Podman notes:**
- `podman compose up -d` works with the same file (requires `podman-compose`).
- `restart: always` under rootless Podman needs an active `systemd` user
  session (`loginctl enable-linger`) or the `podman` systemd unit, otherwise
  containers won't restart after a reboot.
- On SELinux systems (e.g. Fedora) host file mounts like `./httpd.conf` and
  `./prometheus.yml` may need a `:z`/`:Z` suffix.

For building and publishing the container image, see the `container` and
`docker-hub` jobs in `.gitlab-ci.yml`. Image builds use [Podman](https://podman.io/),
which is a drop-in replacement for `docker` in all commands above.