# SPDX-FileCopyrightText: Nucleus <nucleus-ffm@posteo.de>
# SPDX-License-Identifier: AGPL-3.0-or-later

import json
from unittest import mock
from uuid import uuid4

from django.contrib.gis.geos import Polygon
from django.test import SimpleTestCase, TestCase

from .metrics import (observe_subscription_created, observe_subscription_deleted,
                      observe_subscription_heartbeat, parse_user_agent,
                      set_subscription_count, subscription_client_last_seen_metric,
                      subscription_count_metric, subscription_created_metric,
                      subscription_deleted_metric, subscription_heartbeat_metric)
from .models import Subscription
from .tasks import update_subscription_metrics


class UserAgentParsingTests(SimpleTestCase):

    def test_application_user_agent(self):
        self.assertEqual(parse_user_agent("FPAS/1.0.0 (testing)"), ("fpas", "1.0.0"))

    def test_client_name_with_space(self):
        self.assertEqual(
            parse_user_agent("KDE Itinerary/24.12.0 (Linux)"),
            ("kde itinerary", "24.12.0"),
        )

    def test_version_with_prerelease_suffix(self):
        self.assertEqual(
            parse_user_agent("FOSS Warn/0.9.1-beta (Linux)"),
            ("foss warn", "0.9.1-beta"),
        )

    def test_browser_user_agent(self):
        self.assertEqual(
            parse_user_agent("Mozilla/5.0 (X11; Linux x86_64) Firefox/134.0"),
            ("mozilla", "5.0"),
        )

    def test_missing_user_agent(self):
        self.assertEqual(parse_user_agent(None), ("unknown", "unknown"))
        self.assertEqual(parse_user_agent(""), ("unknown", "unknown"))
        self.assertEqual(parse_user_agent("   "), ("unknown", "unknown"))

    def test_user_agent_without_version(self):
        self.assertEqual(parse_user_agent("curl"), ("curl", "unknown"))

    def test_version_is_validated(self):
        self.assertEqual(
            parse_user_agent("Client/../../etc/passwd"),
            ("client", "unknown"),
        )
        self.assertEqual(
            parse_user_agent("Client/" + "1" * 33),
            ("client", "unknown"),
        )

    def test_label_values_are_bounded(self):
        client, version = parse_user_agent("A" * 100 + "/1.0")
        self.assertEqual(client, "a" * 64)
        self.assertEqual(version, "1.0")
        # The parser only looks at the first 255 characters of the header.
        self.assertEqual(parse_user_agent("A" * 300), ("a" * 64, "unknown"))

    def test_control_characters_are_removed(self):
        self.assertEqual(
            parse_user_agent("Bad<>Client/1.0\nInjected: value"),
            ("badclient", "1.0"),
        )


class SubscriptionMetricHelperTests(SimpleTestCase):

    def test_created_subscription_metrics(self):
        suffix = uuid4().hex
        client = f"metrictest{suffix}"
        version = "1.2.3"
        labels = (client, version, "unified_push")

        created_before = subscription_created_metric.labels(*labels)._value.get()
        seen_before = subscription_client_last_seen_metric.labels(*labels)._value.get()

        observe_subscription_created(f"{client}/{version}", "unified_push")

        self.assertEqual(
            subscription_created_metric.labels(*labels)._value.get(),
            created_before + 1,
        )
        self.assertGreater(
            subscription_client_last_seen_metric.labels(*labels)._value.get(),
            seen_before,
        )

    def test_heartbeat_metrics(self):
        suffix = uuid4().hex
        client = f"heartbeattest{suffix}"
        version = "2.0.0"
        labels = (client, version, "unified_push")

        heartbeat_before = subscription_heartbeat_metric.labels(*labels)._value.get()
        seen_before = subscription_client_last_seen_metric.labels(*labels)._value.get()

        observe_subscription_heartbeat(f"{client}/{version}", "unified_push")

        self.assertEqual(
            subscription_heartbeat_metric.labels(*labels)._value.get(),
            heartbeat_before + 1,
        )
        self.assertGreater(
            subscription_client_last_seen_metric.labels(*labels)._value.get(),
            seen_before,
        )

    def test_deleted_subscription_metric(self):
        reason = f"test-{uuid4().hex}"
        deleted_before = subscription_deleted_metric.labels(reason)._value.get()

        observe_subscription_deleted(reason)

        self.assertEqual(
            subscription_deleted_metric.labels(reason)._value.get(),
            deleted_before + 1,
        )

    def test_subscription_count_metric(self):
        push_service = f"test-{uuid4().hex}"

        set_subscription_count(push_service, 7)

        self.assertEqual(
            subscription_count_metric.labels(push_service)._value.get(),
            7,
        )


class SubscriptionMetricViewTests(TestCase):
    fixtures = ["appSettingsDump.json"]

    @mock.patch("subscriptionHandler.views.validate_unified_push_token")
    @mock.patch("subscriptionHandler.views.unified_push.send_notification")
    def test_created_subscription_records_client_and_version(
            self, send_notification, validate_token):
        send_notification.return_value = mock.Mock(status_code=200)
        validate_token.return_value = None

        version = uuid4().hex[:12]
        data = {
            'min_lat': 52.295,
            'max_lat': 52.789,
            'min_lon': 8.591,
            'max_lon': 12.063,
            "push_service": "UNIFIED_PUSH",
            'token': 'https://unifiedpush.kde.org/J9gTXxwbOEKNfeJW'
        }

        response = self.client.post(
            '/subscription/', json.dumps(data), content_type="application/json",
            headers={"user_agent": f"MetricTest/{version}"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            subscription_created_metric.labels(
                "metrictest", version, "unified_push")._value.get(),
            1,
        )

    def test_heartbeat_records_client_and_version(self):
        version = uuid4().hex[:12]
        subscription = Subscription.objects.create(
            token="https://unifiedpush.kde.org/J9gTXxwbOEKNfeJW",
            bounding_box=Polygon.from_bbox((8.591, 52.295, 12.063, 52.789)),
            push_service=Subscription.PushServices.UNIFIED_PUSH,
            user_agent="OldClient/0.1.0",
        )

        response = self.client.put(
            f'/subscription/?subscription_id={subscription.id}',
            headers={"user_agent": f"HeartbeatTest/{version}"},
        )

        self.assertEqual(response.status_code, 200)
        subscription.refresh_from_db()
        self.assertEqual(subscription.user_agent, f"HeartbeatTest/{version}")
        self.assertEqual(
            subscription_heartbeat_metric.labels(
                "heartbeattest", version, "unified_push")._value.get(),
            1,
        )

    def test_unsubscribe_records_deletion_reason(self):
        subscription = Subscription.objects.create(
            token="https://unifiedpush.kde.org/J9gTXxwbOEKNfeJW",
            bounding_box=Polygon.from_bbox((8.591, 52.295, 12.063, 52.789)),
            push_service=Subscription.PushServices.UNIFIED_PUSH,
            user_agent="UnsubscribeTest/1.0.0",
        )
        deleted_before = subscription_deleted_metric.labels("unsubscribe")._value.get()

        response = self.client.delete(
            f'/subscription/?subscription_id={subscription.id}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            subscription_deleted_metric.labels("unsubscribe")._value.get(),
            deleted_before + 1,
        )

    def test_update_subscription_metrics_counts_active_subscriptions(self):
        Subscription.objects.create(
            token="https://unifiedpush.kde.org/J9gTXxwbOEKNfeJW",
            bounding_box=Polygon.from_bbox((8.591, 52.295, 12.063, 52.789)),
            push_service=Subscription.PushServices.UNIFIED_PUSH,
            user_agent="CountTest/1.0.0",
        )

        update_subscription_metrics()

        self.assertEqual(
            subscription_count_metric.labels("unified_push")._value.get(),
            Subscription.objects.filter(
                push_service=Subscription.PushServices.UNIFIED_PUSH).count(),
        )
        self.assertEqual(
            subscription_count_metric.labels("firebase")._value.get(),
            0,
        )
