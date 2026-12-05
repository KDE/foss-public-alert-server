#!/bin/bash
# SPDX-FileCopyrightText: 2022 Volker Krause <vkrause@kde.org>
# SPDX-FileCopyrightText: Nucleus <nucleus-ffm@posteo.de>
# SPDX-License-Identifier: CC0-1.0

set -e

# Directory for persistent secrets (mounted as a volume, e.g. `app-secrets`
# in compose/docker-compose.yml). The container filesystem itself is
# read-only, so secrets must live on a writable volume.
SECRETS_DIR="${SECRETS_DIR:-/app/secrets}"
mkdir -p "$SECRETS_DIR"
chmod 700 "$SECRETS_DIR"

# Generate a secret on first start and persist it on the volume.
# Usage: ensure_file_secret <secret-file> <command...>
ensure_file_secret() {
    local secret_file="$1"
    shift
    if [ ! -s "$secret_file" ]; then
        echo "Generating new secret in $secret_file ..."
        # Scope the umask so it does not leak into later steps in this shell.
        ( umask 177; "$@" > "$secret_file" )
        chmod 600 "$secret_file"
        echo "Done."
    fi
}

# Short, non-reversible fingerprint of a secret file (SHA-256, first 16 hex
# digits). Safe to print to the logs and useful to tell keys apart.
secret_fingerprint() {
    python3 -c 'import hashlib, sys
print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest()[:16])' "$1"
}

# Full secrets are only printed when the operator explicitly opts in, because
# they would otherwise be persisted in container/centralised logs.
show_full_secrets() {
    case "${FPAS_SHOW_SECRETS_ON_CREATE:-}" in
        True|true|1|yes|YES) return 0 ;;
        *) return 1 ;;
    esac
}

print_secret_banner() {
    # $1 = variable name, $2 = file
    local name="$1" file="$2" fp
    fp="$(secret_fingerprint "$file")"
    echo "=============================================================="
    echo " Generated a new ${name} and stored it in:"
    echo "   ${file}"
    echo " Fingerprint (sha256/16): ${fp}"
    if show_full_secrets; then
        echo " WARNING: FPAS_SHOW_SECRETS_ON_CREATE is set - printing the secret."
        echo "   ${name}=$(cat "$file")"
    fi
    echo " Back up this file (or the app-secrets volume) to survive volume loss."
    echo " Print it later with:"
    echo "   docker exec <container> cat ${file}"
    echo "=============================================================="
}

print_vapid_banner() {
    local priv_file="$SECRETS_DIR/vapid_private_key"
    local pub_file="$SECRETS_DIR/vapid_public_key"
    local fp
    fp="$(secret_fingerprint "$priv_file")"
    echo "=============================================================="
    echo " Generated a new WebPush VAPID key pair:"
    echo "   private key: ${priv_file} (fingerprint sha256/16: ${fp})"
    echo "   public key : $(cat "$pub_file")"
    if show_full_secrets; then
        echo " WARNING: FPAS_SHOW_SECRETS_ON_CREATE is set - printing the private key."
        echo "   WEB_PUSH_CONFIG_PRIVATE_KEY=$(cat "$priv_file")"
        echo "   WEB_PUSH_CONFIG_PUBLIC_KEY=$(cat "$pub_file")"
    fi
    echo " Back up ${SECRETS_DIR} to survive volume loss."
    echo " Print the keys later with:"
    echo "   docker exec <container> cat ${priv_file} ${pub_file}"
    echo "=============================================================="
}

# ---------------------------------------------------------------------------
# Django SECRET_KEY
# ---------------------------------------------------------------------------
# The settings read the legacy `DJANOG_SECRET_KEY` spelling on the current
# branch; once the `DJANOG_` typo fix from the bugfixes branch is merged, the
# correct `DJANGO_SECRET_KEY` name is used. Export both so this works either
# way. TODO: drop the DJANOG_ export after that merge.
# ---------------------------------------------------------------------------
if [ -z "${DJANGO_SECRET_KEY:-}" ] && [ -z "${DJANOG_SECRET_KEY:-}" ]; then
    secret_file="$SECRETS_DIR/django_secret_key"
    secret_was_present=0
    [ -s "$secret_file" ] && secret_was_present=1
    ensure_file_secret "$secret_file" \
        python3 -c "import secrets; print(secrets.token_urlsafe(50))"
    DJANGO_SECRET_KEY="$(cat "$secret_file")"
    export DJANGO_SECRET_KEY
    if [ "$secret_was_present" -eq 0 ]; then
        print_secret_banner "DJANGO_SECRET_KEY" "$secret_file"
    fi
fi
# Keep both spellings in sync so an operator-provided value is picked up no
# matter which name the current settings module reads.
if [ -n "${DJANGO_SECRET_KEY:-}" ] && [ -z "${DJANOG_SECRET_KEY:-}" ]; then
    export DJANOG_SECRET_KEY="$DJANGO_SECRET_KEY"
fi
if [ -n "${DJANOG_SECRET_KEY:-}" ] && [ -z "${DJANGO_SECRET_KEY:-}" ]; then
    export DJANGO_SECRET_KEY="$DJANOG_SECRET_KEY"
fi

# ---------------------------------------------------------------------------
# VAPID key pair for WebPush (WEB_PUSH_CONFIG_PRIVATE_KEY / _PUBLIC_KEY)
# ---------------------------------------------------------------------------
# The two keys always belong together. If the operator set both via the
# environment, use those. Otherwise generate a fresh pair on first start and
# persist it, so that it survives container restarts and updates.
#
# The generated values use the same "raw" base64url format as the defaults in
# settings.py (32-byte private key, 65-byte uncompressed public key), which is
# what pywebpush (via py_vapid) and the clients expect.
# ---------------------------------------------------------------------------
if { [ -n "${WEB_PUSH_CONFIG_PRIVATE_KEY:-}" ] && [ -z "${WEB_PUSH_CONFIG_PUBLIC_KEY:-}" ]; } || \
   { [ -z "${WEB_PUSH_CONFIG_PRIVATE_KEY:-}" ] && [ -n "${WEB_PUSH_CONFIG_PUBLIC_KEY:-}" ]; }; then
    echo "ERROR: set both WEB_PUSH_CONFIG_PRIVATE_KEY and WEB_PUSH_CONFIG_PUBLIC_KEY, or neither." >&2
    exit 1
fi

if [ -z "${WEB_PUSH_CONFIG_PRIVATE_KEY:-}" ] && [ -z "${WEB_PUSH_CONFIG_PUBLIC_KEY:-}" ]; then
    vapid_was_present=1
    [ -s "$SECRETS_DIR/vapid_private_key" ] || vapid_was_present=0
    [ -s "$SECRETS_DIR/vapid_public_key" ] || vapid_was_present=0
    if [ "$vapid_was_present" -eq 0 ]; then
        echo "Generating new VAPID key pair ..."
        (
            umask 177
            uv run --no-sync --no-cache python - "$SECRETS_DIR" <<'PY'
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid01, b64urlencode
from py_vapid.utils import num_to_bytes

vapid = Vapid01()
vapid.generate_keys()
private_b64 = b64urlencode(
    num_to_bytes(vapid.private_key.private_numbers().private_value, 32)
)
public_b64 = b64urlencode(
    vapid.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
)

secrets_dir = Path(sys.argv[1])
secrets_dir.joinpath("vapid_private_key").write_text(private_b64)
secrets_dir.joinpath("vapid_public_key").write_text(public_b64)
PY
        )
        chmod 600 "$SECRETS_DIR/vapid_private_key" "$SECRETS_DIR/vapid_public_key"
        echo "Done."
        print_vapid_banner
    fi
    export WEB_PUSH_CONFIG_PRIVATE_KEY="$(cat "$SECRETS_DIR/vapid_private_key")"
    export WEB_PUSH_CONFIG_PUBLIC_KEY="$(cat "$SECRETS_DIR/vapid_public_key")"
fi

rm -rf /tmp/fpas-metrics
mkdir -p /tmp/fpas-metrics
chmod 755 /tmp/fpas-metrics
chown www-data /tmp/fpas-metrics
export PROMETHEUS_MULTIPROC_DIR=/tmp/fpas-metrics

uv run --no-sync --no-cache manage.py collectstatic --clear --no-input
uv run --no-sync --no-cache manage.py migrate

uv run --no-sync --no-cache celery -A foss_public_alert_server worker --loglevel=INFO -n general --concurrency 4 &
uv run --no-sync --no-cache celery -A foss_public_alert_server worker --loglevel=INFO -Q push_notifications -n notifications --concurrency 1 &
uv run --no-sync --no-cache celery -A foss_public_alert_server beat -l INFO --scheduler django_celery_beat.schedulers:DatabaseScheduler &
uv run --no-sync --no-cache celery -A foss_public_alert_server flower --url_prefix=flower &

uv run --no-sync --no-cache uwsgi --socket :3032 --http :8000 --uid www-data --wsgi-file /app/foss_public_alert_server/wsgi.py
