# SPDX-FileCopyrightText: Nucleus <nucleus-ffm@posteo.de>
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Prometheus metrics for subscription handling.

The raw ``User-Agent`` header is untrusted input and has unbounded cardinality:
browsers, HTTP libraries and misbehaving clients can send a different value on
every request. It must therefore never be used directly as a Prometheus label.

Instead, the value is reduced to a ``client``/``version`` pair (for example
``FOSS Warn/0.9.1 (Linux)`` becomes ``client="foss warn"`` and
``version="0.9.1"``) and anything that cannot be parsed is reported as
``unknown``. This keeps the label sets small enough for Prometheus while still
answering the question "which clients and versions use this server?".
"""

import functools
import logging
import re
import time

from prometheus_client import Counter, Gauge

logger = logging.getLogger(__name__)

UNKNOWN = "unknown"

# Subscription.user_agent is a CharField(max_length=255).
MAX_USER_AGENT_LENGTH = 255
MAX_CLIENT_LENGTH = 64
MAX_VERSION_LENGTH = 32

# A product token is "name/version". The name may contain spaces (for example
# "KDE Itinerary/24.12"), so only stop at the version separator or a delimiter.
_PRODUCT_RE = re.compile(
    r"^\s*(?P<product>[^/()\s]+(?: [^/()\s]+)*?)\s*/\s*(?P<version>[^\s()]+)"
)
_VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+~-]*$")
_CLIENT_INVALID_RE = re.compile(r"[^a-z0-9 ._+~-]+")
_WHITESPACE_RE = re.compile(r"\s+")


subscription_created_metric = Counter(
    "fpas_subscription_created",
    "Newly created subscriptions by client, client version and push service.",
    ["client", "version", "push_service"],
)

subscription_heartbeat_metric = Counter(
    "fpas_subscription_heartbeat",
    "Subscription heartbeats by client, client version and push service.",
    ["client", "version", "push_service"],
)

subscription_client_last_seen_metric = Gauge(
    "fpas_subscription_client_last_seen_timestamp_seconds",
    "Unix time when a client version last created or refreshed a subscription.",
    ["client", "version", "push_service"],
    multiprocess_mode="mostrecent",
)

subscription_deleted_metric = Counter(
    "fpas_subscription_deleted",
    "Deleted subscriptions by reason.",
    ["reason"],
)

subscription_count_metric = Gauge(
    "fpas_subscription_count",
    "Number of active subscriptions by push service.",
    ["push_service"],
    multiprocess_mode="mostrecent",
)


def _normalise_client(value: str) -> str:
    """Reduce a client name to a small, stable label value."""
    value = value.strip().lower()
    value = _CLIENT_INVALID_RE.sub("", value)
    value = _WHITESPACE_RE.sub(" ", value).strip(" ._+~-")
    return value[:MAX_CLIENT_LENGTH] or UNKNOWN


def _normalise_version(value: str) -> str:
    """Reduce a version to a small, stable label value."""
    value = value.strip()
    if len(value) > MAX_VERSION_LENGTH or not _VERSION_RE.match(value):
        return UNKNOWN
    return value


def parse_user_agent(user_agent: str | None) -> tuple[str, str]:
    """Extract a ``(client, version)`` pair from a User-Agent header.

    Only the first product token is considered, which is the convention used by
    application clients such as ``FPAS/1.0.0``. Values that do not contain a
    version are reported with ``version="unknown"``. The result is safe to use
    as Prometheus label values.
    """
    if not user_agent:
        return UNKNOWN, UNKNOWN

    user_agent = user_agent.strip()[:MAX_USER_AGENT_LENGTH]
    if not user_agent:
        return UNKNOWN, UNKNOWN

    match = _PRODUCT_RE.match(user_agent)
    if match:
        client = match.group("product")
        version = match.group("version")
    else:
        # No "name/version" token: keep the first word as the client name and
        # report an unknown version rather than guessing.
        client = re.split(r"[\s(]", user_agent, maxsplit=1)[0]
        version = UNKNOWN

    return _normalise_client(client), _normalise_version(version)


def subscription_push_service_label(subscription) -> str:
    """Return the stable lowercase push service label for a subscription."""
    try:
        display = subscription.get_push_service_display()
    except Exception:
        logger.exception("Failed to determine push service label")
        return UNKNOWN
    return str(display).lower() if display is not None else UNKNOWN


def _metrics_safe(func):
    """Never let a metrics problem break subscription handling."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception:
            logger.exception("Failed to update subscription metric")
    return wrapper


@_metrics_safe
def observe_subscription_created(user_agent: str | None, push_service: str) -> None:
    """Record a newly created subscription."""
    client, version = parse_user_agent(user_agent)
    subscription_created_metric.labels(client, version, push_service).inc()
    subscription_client_last_seen_metric.labels(client, version, push_service).set(time.time())


@_metrics_safe
def observe_subscription_heartbeat(user_agent: str | None, push_service: str) -> None:
    """Record a subscription heartbeat or update."""
    client, version = parse_user_agent(user_agent)
    subscription_heartbeat_metric.labels(client, version, push_service).inc()
    subscription_client_last_seen_metric.labels(client, version, push_service).set(time.time())


@_metrics_safe
def observe_subscription_deleted(reason: str) -> None:
    """Record a deleted subscription by reason."""
    subscription_deleted_metric.labels(reason).inc()


@_metrics_safe
def set_subscription_count(push_service: str, count: int) -> None:
    """Set the current number of active subscriptions for a push service."""
    subscription_count_metric.labels(push_service).set(count)
