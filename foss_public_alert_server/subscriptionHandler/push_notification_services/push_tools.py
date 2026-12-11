# SPDX-FileCopyrightText: Nucleus <nucleus-ffm@posteo.de>
# SPDX-License-Identifier: AGPL-3.0-or-later

import logging
import tldextract
import socket
from ipaddress import ip_address
from django.core.validators import URLValidator
from django.core.exceptions import ValidationError
from urllib.parse import urlsplit
from datetime import datetime, timezone
from subscriptionHandler.models import ConnectionFlag
from ..exceptions import PushNotificationTimeoutException, UnifiedPushTokenValidationException, \
    PushNotificationException

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def setTimeoutFlag(distributor_url:str, error_msg:str) -> None:
    """
    create a new timeout flag in the database. The flag is created from the domain name of the distributor_url
    :param distributor_url: the server url
    :param error_msg: the error message why the flag is set
    :return: None
    """
    extracted_domain = tldextract.extract(distributor_url.lower())
    if extracted_domain.subdomain:
        push_server_url = f"{extracted_domain.subdomain}.{extracted_domain.domain}.{extracted_domain.suffix}"
    else:
        push_server_url = f"{extracted_domain.domain}.{extracted_domain.suffix}"
    # check if there is already an entry for this url, and if yes update this entry, if not, create a new one
    if ConnectionFlag.objects.filter(hostname=push_server_url).update(set_time_stamp=datetime.now(timezone.utc)) == 0:
        flag = ConnectionFlag(
            hostname=push_server_url,
            time_out=True,
            error_message=error_msg[:255]
        )
        flag.save()

def checkTimeoutFlag(distributor_url:str):
    """
    check for the given distributor url if the server has an active timeout flag
    :param distributor_url: the UnifiedPush endpoint
    :return: None
    :raise PushNotificationTimeoutException if the server has an active timeout flag
    """
    extracted_domain = tldextract.extract(distributor_url.lower())
    if extracted_domain.subdomain:
        push_server_url = f"{extracted_domain.subdomain}.{extracted_domain.domain}.{extracted_domain.suffix}"
    else:
        push_server_url = f"{extracted_domain.domain}.{extracted_domain.suffix}"
    try:
        flag = ConnectionFlag.objects.get(hostname=push_server_url)
    except ConnectionFlag.DoesNotExist:
        return
    timedelta = datetime.now(timezone.utc) - flag.set_time_stamp
    # check if the flag has expired
    if timedelta.seconds > 300: # Expire the flag after 5 minutes
        logger.debug(f"Timeout flag {flag.hostname} has expired. Deleting...")
        flag.delete()
        return
    # if the flag is still valid, raise an exception
    if flag.time_out:
        logger.debug(f"Timeout flag for {push_server_url} has been set at {flag.set_time_stamp}")
        raise PushNotificationTimeoutException(f"Timeout flag for {push_server_url} has been set at {flag.set_time_stamp}")


def validate_unified_push_token(token, default_port=443):
    """
    check if the given UnifiedPush token is a valid non-local URL and not from a blacklisted server
    :param default_port:
    :param token: the UnifiedPush endpoint to check
    :return: None
    :raise UnifiedPushTokenValidationException if the URL is invalid or blacklisted
    """

    # check for syntactically invalid URLs or wrong scheme
    validator = URLValidator(schemes=["https"])
    try:
        validator(token)
    except ValidationError:
        raise UnifiedPushTokenValidationException("UnifiedPush endpoint is not a valid https: URL")

    # check that url is not a local IP
    parsed_url = urlsplit(token)
    try:
        hostname = parsed_url.hostname
        port = parsed_url.port or default_port
    except ValueError:
        raise UnifiedPushTokenValidationException("Invalid UnifiedPush URL")

    if not isinstance(hostname, str):
        raise UnifiedPushTokenValidationException(
            "Invalid UnifiedPush URL"
        )

    hostname = hostname.rstrip(".").lower()
    if not hostname:
        raise UnifiedPushTokenValidationException(
            "Invalid UnifiedPush URL"
        )

    if parsed_url.password or parsed_url.username:
        raise UnifiedPushTokenValidationException(
            "Invalid UnifiedPush URL"
        )

    # ntfy.sh allows us to publish 250 msg per day and stops sending acks afterward
   # which results in a timeout exceptions after 10s
    blacklisted_server = ["ntfy.sh"]
    if blacklisted_server.__contains__(hostname):
        raise UnifiedPushTokenValidationException(
            f"Your UnifiedPush Server {hostname} is blocked. We can not reliably deliver push notifications to this server. Please choose another one.")

    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, TimeoutError):
        # this might be only a temporal issue with DNS
        raise PushNotificationException("DNS error")
    except UnicodeError:
        raise UnifiedPushTokenValidationException(
            "Invalid UnifiedPush URL"
        )

    addresses = []
    for i in infos:
        addr = i[4][0]
        # addr can contain a network interface, we reject these scoped addresses
        if isinstance(addr, str) and "%" in addr:
            raise UnifiedPushTokenValidationException(
                "Token uses a scoped ip address"
            )
        try:
            ip = ip_address(addr)
        except ValueError:
            raise UnifiedPushTokenValidationException(
                "Invalid UnifiedPush URL"
            )
        # Check if address is globally reachable and not a local url
        if not ip.is_global:
            raise UnifiedPushTokenValidationException(
                "Local IP address is not a valid UnifiedPush endpoint."
            )
        if addr not in addresses:
            addresses.append(addr)

    if len(addresses) <= 0:
        raise UnifiedPushTokenValidationException(
            "Token does not resolve"
        )
