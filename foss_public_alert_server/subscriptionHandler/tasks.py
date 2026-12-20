# SPDX-FileCopyrightText: Nucleus <nucleus-ffm@posteo.de>
# SPDX-License-Identifier: AGPL-3.0-or-later

import json
import logging

from datetime import datetime, timedelta, timezone
from celery import shared_task, Task

from alertHandler.models import Alert
from requests import ReadTimeout, RequestException, HTTPError, ConnectionError

from django.db.models import Count

from .exceptions import PushNotificationException, PushNotificationExpiredException
from .metrics import observe_subscription_deleted, set_subscription_count
from .models import ConnectionFlag, Subscription
from configuration.models import AppSetting
from .push_notification_services import unified_push, apn, firebase, unified_push_encrpted

from prometheus_client import Counter

from .push_notification_services.push_tools import validate_unified_push_token

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

push_post_metric = Counter('fpas_push_post_count', 'Posted push notifications', ['status'])
push_expire_metric = Counter('fpas_push_expire_count', 'Expired push notifications', ['reason'])


@shared_task(name="task.remove_old_subscriptions")
def remove_old_subscription():
    """
    deletes all subscription which hasn't sent a heartbeat since the in the settings defined number of days
    or have a push error counter above the defined limit
    """
    inactive_timeout = AppSetting.get("DAYS_INACTIVE_TIMEOUT")
    if inactive_timeout < 1:
        logger.error(f"Invalid DAYS_INACTIVE_TIMEOUT setting! {inactive_timeout}")
        return
    cutoff_time = datetime.now(timezone.utc) - timedelta(days=inactive_timeout)

    msg = {'type': 'unsubscribe',
           'message': "Your subscription timed out and has been deleted."
                      " Please renew your subscription."}
    for subscription in Subscription.objects.filter(last_heartbeat__lt=cutoff_time):
        try:
            match subscription.push_service:
                case subscription.PushServices.UNIFIED_PUSH:
                    unified_push.send_notification(subscription.token, json.dumps(msg))
                case subscription.PushServices.UNIFIED_PUSH_ENCRYPTED:
                    unified_push_encrpted.send_notification(subscription.token,
                                                            json.dumps(msg),
                                                            auth_key=subscription.auth_key,
                                                            p256dh_key=subscription.p256dh_key,
                                                            vapid_public_key=subscription.vapid_public_key)
                case subscription.PushServices.APN:
                    apn.send_notification(subscription.token, "", "", "", "", "")
                case subscription.PushServices.FIREBASE:
                    firebase.send_notification(subscription.token, json.dumps(msg))
        except (PushNotificationException, ConnectionError, HTTPError, ReadTimeout, RequestException):
            pass
        subscription.delete()
        push_expire_metric.labels("inactive").inc(1)
        observe_subscription_deleted("inactive")


class NotificationBaseTask(Task):
    def on_failure(self, exc, task_id, args, kwargs, einfo) -> None:
        """The notification was unsuccessful.

        This handler will be executed after a task has failed. In our case, after all retries have failed.
        As we can not deliver any push notifications, we increase the error counter, and we delete the subscription
        when the error counter exceeds the max number defined in the settings to enforce a resubscribe from the client.
        :param exc: (Exception) - The exception raised by the task.
        :param task_id:
        :param args: (Tuple) - Original arguments for the task that failed.
        :param kwargs: (Dict) - Original keyword arguments for the task that failed.
        :param einfo:
        :return: None
        """
        # Only delete the subscriptions if we raised a PushNotificatioinException.
        # This avoids deleting subscriptions due to internal errors
        subscription_id = args[0]
        if isinstance(exc, PushNotificationException):
            # increase error counter by one
            logger.debug(f"Increase error counter of subscription {subscription_id}")
            subscription = Subscription.objects.get(id=subscription_id)
            subscription.error_counter += 1

            # delete subscription of error counter exceeds the max number
            if subscription.error_counter > AppSetting.get("NUMBER_OF_PUSH_ERRORS_BEFORE_DELETING"):
                logger.debug(f"Subscription {subscription_id} has reached the max error number. Deleting.")
                subscription.delete()
                push_expire_metric.labels("error").inc(1)
                observe_subscription_deleted("error")
            else:
                subscription.save()
        elif isinstance(exc, PushNotificationExpiredException):
            # The push notification subscription on the push server expired,
            # we can not push anymore to this server
            logger.debug(f"Subscription {subscription_id} has an expired push registration. Deleting.")
            Subscription.objects.filter(id=subscription_id).delete()
            observe_subscription_deleted("expired")

    def on_success(self, retval, task_id, args, kwargs) -> None:
        """The notification was successful.

         We can reset the error counter to 0 again.

        :param retval:
        :param task_id:
        :param args: Original arguments for the task that failed.
        :param kwargs: Original keyword arguments for the task that failed.
        :return: None
        """
        subscription_id = args[0]
        subscription = Subscription.objects.get(id=subscription_id)
        subscription.error_counter = 0
        subscription.save()

@shared_task(name="task.send_notification",
             bind=True,
             autoretry_for=(PushNotificationException,),
             retry_backoff=True,
             retry_backoff_max=1800, # 1800s = 30min
             retry_kwargs={'max_retries': 30 }, # results in 10h
             base=NotificationBaseTask)
def send_one_notification(self, subscription_id, msg)  -> None:
    """
    send one push notification.

    As these requests can fail, we use a retry policy with 12 tries and an exponential backoff.
    The last try wil be after ~34min
    :param self:
    :param subscription_id: the id of the subscription
    :param msg: the payload to send via the push notification
    :return: None
    :raise PushNotificationException: in case the push notification couldn't deliver
    """
    subscription = Subscription.objects.get(id=subscription_id)
    logger.debug("Sending push notification")
    try:
        match subscription.push_service:
            case subscription.PushServices.UNIFIED_PUSH:
                unified_push.send_notification(subscription.token, json.dumps(msg))
            case subscription.PushServices.UNIFIED_PUSH_ENCRYPTED:
                unified_push_encrpted.send_notification(subscription.token,
                                                        json.dumps(msg),
                                                        auth_key=subscription.auth_key,
                                                        p256dh_key=subscription.p256dh_key,
                                                        vapid_public_key=subscription.vapid_public_key)
            case subscription.PushServices.APN:
                apn.send_notification(subscription.token, "", "", "", "", "")
            case subscription.PushServices.FIREBASE:
                firebase.send_notification(subscription.token, json.dumps(msg))
    except PushNotificationException as e:
        push_post_metric.labels(e.error_code).inc(1)
        # reraise exception to make the task fail, to use the retry policy
        raise PushNotificationException
    push_post_metric.labels("200").inc(1)


def check_for_alerts_and_send_notifications(alert: Alert, is_update: bool = False) -> None:
    """
    check for the given alert if there is a subscription that wants to get a notification
    :return: None
    """
    msg = {
        'type': 'added' if not is_update else 'update',
        'alert_id': str(alert.id)
        }
    for subscription in Subscription.objects.filter(bounding_box__intersects=alert.area):
        # send push notification task to celery to free the alert parsing worker
        send_one_notification.apply_async(
            args=[subscription.id, msg],
            # @TODO(Nucleus): we may want to use task routes instead of hardcoding the queue name here
            queue='push_notifications'
        )
        # @TODO(Nucleus): check performance
    pass


@shared_task(name="task.expire_connection_flags")
def expire_connection_flags() -> None:
    """
    Delete old connection flag table entries to prevent that from growing without bounds.
    """
    cutoff_time = datetime.now(timezone.utc) - timedelta(days=60)
    ConnectionFlag.objects.filter(set_time_stamp__lt=cutoff_time).delete()


@shared_task(name="task.update_subscription_metrics")
def update_subscription_metrics() -> None:
    """
    Refresh the active subscription gauge used by Prometheus/Grafana.

    The per-client counters are updated on the request path. The total number
    of active subscriptions is a snapshot, so it is refreshed periodically from
    the database.
    """
    counts = {
        row["push_service"]: row["count"]
        for row in Subscription.objects.values("push_service").annotate(count=Count("id"))
    }
    for push_service in Subscription.PushServices:
        set_subscription_count(push_service.name.lower(), counts.get(push_service.value, 0))
