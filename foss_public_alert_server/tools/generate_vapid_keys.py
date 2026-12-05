# SPDX-FileCopyrightText: Nucleus <nucleus-ffm@posteo.de>
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Generate a WebPush VAPID key pair.

Prints the pair in the raw base64url format expected by the server settings
(``WEB_PUSH_CONFIG_PRIVATE_KEY`` / ``WEB_PUSH_CONFIG_PUBLIC_KEY``).

Usage:
    uv run python tools/generate_vapid_keys.py
"""

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid01, b64urlencode
from py_vapid.utils import num_to_bytes


def main() -> None:
    vapid = Vapid01()
    vapid.generate_keys()
    private_key = b64urlencode(
        num_to_bytes(vapid.private_key.private_numbers().private_value, 32)
    )
    public_key = b64urlencode(
        vapid.public_key.public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
    )
    print(f"WEB_PUSH_CONFIG_PRIVATE_KEY={private_key}")
    print(f"WEB_PUSH_CONFIG_PUBLIC_KEY={public_key}")


if __name__ == "__main__":
    main()
