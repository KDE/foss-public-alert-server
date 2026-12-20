<!--
SPDX-FileCopyrightText: Nucleus <nucleus-ffm@posteo.de>
SPDX-License-Identifier: CC0-1.0
-->

# Metrics

Prometheus metrics are exported on the application's `/metrics` endpoint
(`django_prometheus.urls`). They are scraped by the Prometheus instance in
`compose/prometheus.yml` and rendered in Grafana.

## Subscription client metrics

These metrics answer "which clients and versions use this server?" without
putting the raw `User-Agent` header into Prometheus, where it would create
unbounded cardinality.

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `fpas_subscription_created_total` | counter | `client`, `version`, `push_service` | Newly created subscriptions. |
| `fpas_subscription_heartbeat_total` | counter | `client`, `version`, `push_service` | Successful subscription heartbeats / updates. |
| `fpas_subscription_client_last_seen_timestamp_seconds` | gauge | `client`, `version`, `push_service` | Unix time the client version last created or refreshed a subscription. |
| `fpas_subscription_deleted_total` | counter | `reason` | Deleted subscriptions (`unsubscribe`, `inactive`, `error`, `expired`). |
| `fpas_subscription_count` | gauge | `push_service` | Current number of active subscriptions. Refreshed every 5 minutes from the database. |

### User-Agent parsing

The first product token from the `User-Agent` header is used:

| Header | `client` | `version` |
|---|---|---|
| `FPAS/1.0.0 (testing)` | `fpas` | `1.0.0` |
| `KDE Itinerary/24.12.0 (Linux)` | `kde itinerary` | `24.12.0` |
| `FOSS Warn/0.9.1-beta (Linux)` | `foss warn` | `0.9.1-beta` |
| `Mozilla/5.0 (X11; Linux x86_64) Firefox/134.0` | `mozilla` | `5.0` |
| `curl` | `curl` | `unknown` |
| missing / unparseable | `unknown` | `unknown` |

The client name is lower-cased, limited to 64 characters and stripped to
`[a-z0-9 ._+~-]`. The version must look like a version (letters, digits, `.`,
`_`, `+`, `~`, `-`) and is limited to 32 characters; anything else becomes
`unknown`. A client cannot inflate the metric cardinality with arbitrary
header text.

`push_service` is the lower-cased enum name: `unified_push`,
`unified_push_encrypted`, `apn` or `firebase`.

### Example Grafana queries

Clients and versions seen in the last 24 hours:

```promql
count by (client, version) (
  time() - fpas_subscription_client_last_seen_timestamp_seconds < 86400
)
```

New subscriptions per client and version (last 24 hours):

```promql
sum by (client, version) (
  increase(fpas_subscription_created_total[24h])
)
```

Heartbeat rate per client and version:

```promql
sum by (client, version) (
  rate(fpas_subscription_heartbeat_total[$__rate_interval])
)
```

Subscription churn by reason:

```promql
sum by (reason) (
  increase(fpas_subscription_deleted_total[$__rate_interval])
)
```

Active subscriptions by push service:

```promql
fpas_subscription_count
```

## Existing metrics

| Metric | Labels | Where |
|---|---|---|
| `fpas_feed_fetch_time` | `feed` | Last CAP feed fetch duration in seconds. |
| `fpas_feed_fetch_status` | `feed` | `1` if the last fetch succeeded, `0` if it failed. |
| `fpas_feed_last_fetch_timestamp_seconds` | `feed` | Unix time of the last fetch attempt. `time() - metric` is the exact staleness. |
| `fpas_alert_count` | `feed` | Active alerts per feed. |
| `fpas_push_post_count_total` | `status` | Push notification posts by HTTP status. |
| `fpas_push_expire_count_total` | `reason` | Expired push subscriptions. |

With `fpas_feed_fetch_status` and `fpas_feed_last_fetch_timestamp_seconds`,
alerting rules such as "feed not fetched for 15 minutes", "feed failing for 30
minutes" and "total active alerts dropped to zero" are possible.

## Further useful metrics

Feeds that never reported since the workers started still have no series at
all, so Grafana cannot name them. A `fpas_feed_info{feed,name,country,format,official}`
gauge set to `1` once per configured feed would make them visible via
`fpas_feed_info unless on(feed) fpas_feed_fetch_time` and could carry feed
metadata into tables. Cardinality is bounded by the feed count. Free-text values
such as feed warnings must stay in the database and out of Prometheus.

For push notifications, adding `push_service` (and optionally the parsed
`client`/`version`) to `fpas_push_post_count_total` would make it possible to
see which client versions fail to receive notifications.
