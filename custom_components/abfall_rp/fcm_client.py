"""FcmPushClient hardened against what the provider's messages really look like."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from firebase_messaging import FcmPushClient

if TYPE_CHECKING:
    from firebase_messaging.proto.mcs_pb2 import DataMessageStanza

_LOGGER = logging.getLogger(__name__)

# app_data header -> the parameter the library expects to be its only content.
_HEADER_PARAMETERS = {"crypto-key": "dh=", "encryption": "salt="}


class RobustFcmPushClient(FcmPushClient):
    """Work around two ways a single message can end the library's client.

    firebase-messaging 0.4.5 strips `dh=` from the `crypto-key` header and
    base64-decodes the rest. The provider's messages carry a second parameter
    (`dh=...; p256ecdsa=...`) and no padding, so decoding raises. The exception
    ends the listener for good, and as the message was never acknowledged it
    would be delivered again, and fail again, after every reconnect.
    """

    def _app_data_by_key(
        self,
        p: DataMessageStanza,
        key: str,
        do_not_raise: bool = False,  # noqa: FBT001, FBT002 - library signature
    ) -> str:
        """Reduce the crypto headers to the one parameter the library reads."""
        value = super()._app_data_by_key(p, key, do_not_raise)
        prefix = _HEADER_PARAMETERS.get(key)
        if prefix is None:
            return value
        for part in value.replace(",", ";").split(";"):
            parameter = part.strip()
            if parameter.startswith(prefix):
                encoded = parameter.removeprefix(prefix).rstrip("=")
                return prefix + encoded + "=" * (-len(encoded) % 4)
        return value

    def _handle_data_message(self, msg: DataMessageStanza) -> None:
        """Skip (and thereby acknowledge) a message that cannot be decoded."""
        try:
            super()._handle_data_message(msg)
        except Exception:
            _LOGGER.exception(
                "FCM-Nachricht %s nicht lesbar, wird übersprungen", msg.persistent_id
            )

    @property
    def is_dead(self) -> bool:
        """Return True if the client gave up and will not recover by itself."""
        return not self.do_listen or any(task.done() for task in self.tasks)
