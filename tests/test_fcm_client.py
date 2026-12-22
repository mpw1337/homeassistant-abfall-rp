"""Tests for the hardened FCM client, using really encrypted messages."""

import json
import os
from base64 import urlsafe_b64encode
from unittest.mock import MagicMock

import http_ece
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from firebase_messaging.proto.mcs_pb2 import DataMessageStanza

from custom_components.abfall_rp.fcm_client import RobustFcmPushClient

APP_ID = "wp:receiver.push.com#test"
PAYLOAD = {
    "notification": {
        "title": "Birkenheide",
        "body": "Mittwoch, 23.12.2026 - Bioabfall",
    }
}


def _b64(raw, *, padded=False):
    encoded = urlsafe_b64encode(raw).decode()
    return encoded if padded else encoded.rstrip("=")


def _public_bytes(key):
    return key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


@pytest.fixture
def receiver():
    key = ec.generate_private_key(ec.SECP256R1())
    secret = os.urandom(16)
    credentials = {
        "keys": {
            "private": _b64(
                key.private_bytes(
                    serialization.Encoding.DER,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            ),
            "secret": _b64(secret),
        },
        "gcm": {"app_id": APP_ID},
    }
    return key, secret, credentials


def _message(receiver, crypto_key_format, *, padded=False):
    key, secret, _ = receiver
    sender = ec.generate_private_key(ec.SECP256R1())
    salt = os.urandom(16)
    message = DataMessageStanza()
    message.persistent_id = "p1"
    message.raw_data = http_ece.encrypt(
        json.dumps(PAYLOAD).encode(),
        salt=salt,
        private_key=sender,
        dh=_public_bytes(key),
        auth_secret=secret,
        version="aesgcm",
    )
    headers = {
        "subtype": APP_ID,
        "content-encoding": "aesgcm",
        "encryption": f"salt={_b64(salt, padded=padded)}",
        "crypto-key": crypto_key_format.format(
            dh=_b64(_public_bytes(sender), padded=padded),
            vapid=_b64(_public_bytes(ec.generate_private_key(ec.SECP256R1()))),
        ),
    }
    for name, value in headers.items():
        message.app_data.add(key=name, value=value)
    return message


@pytest.mark.parametrize("padded", [True, False])
@pytest.mark.parametrize(
    "crypto_key_format",
    [
        "dh={dh}",
        # What the SCRAPP backend really sends (captured on 2026-12-22).
        "dh={dh}; p256ecdsa={vapid}",
        "p256ecdsa={vapid};dh={dh}",
    ],
)
def test_decrypts_every_crypto_key_header_shape(receiver, crypto_key_format, padded):
    callback = MagicMock()
    client = RobustFcmPushClient(callback, MagicMock(), receiver[2])

    client._handle_data_message(_message(receiver, crypto_key_format, padded=padded))

    callback.assert_called_once_with(PAYLOAD, "p1", None)


def test_undecodable_message_is_skipped_instead_of_raising(receiver, caplog):
    """An exception here would shut the client down and never ack the message."""
    callback = MagicMock()
    client = RobustFcmPushClient(callback, MagicMock(), receiver[2])

    client._handle_data_message(_message(receiver, "dh=broken"))

    callback.assert_not_called()
    assert "p1" in caplog.text


def test_is_dead_reflects_listener_state():
    client = RobustFcmPushClient(MagicMock(), MagicMock(), {})
    running, finished = MagicMock(), MagicMock()
    running.done.return_value = False
    finished.done.return_value = True

    client.do_listen = True
    client.tasks = [running, running]
    assert client.is_dead is False
    # The library returns from its listen task when the first connect fails.
    client.tasks = [finished, running]
    assert client.is_dead is True
    client.tasks = [running, running]
    client.do_listen = False
    assert client.is_dead is True
