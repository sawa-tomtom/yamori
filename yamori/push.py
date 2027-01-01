"""スマホへのプッシュ通知(Web Push)。"""
import base64
import json
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid02
from pywebpush import WebPushException, webpush

log = logging.getLogger("yamori")

# 登録を受け付ける通知サービス(Google, Apple, Mozilla, Microsoft)
PUSH_HOSTS = ("fcm.googleapis.com", ".push.apple.com",
              ".push.services.mozilla.com", ".notify.windows.com")


def allowed_endpoint(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and any(
        host.endswith(h) if h.startswith(".") else host == h for h in PUSH_HOSTS)


class Push:
    def __init__(self, store, key_path):
        self.store = store
        self.key_path = str(key_path)
        if not Path(self.key_path).exists():
            key = Vapid02()
            key.generate_keys()
            key.save_key(self.key_path)
        public = Vapid02.from_file(self.key_path).public_key.public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint)
        self.public_key = base64.urlsafe_b64encode(public).rstrip(b"=").decode()

    def send(self, text):
        """登録された全端末に送り、成功した台数を返す。"""
        sent = 0
        for sub in self.store.subscriptions():
            try:
                webpush(sub, text, vapid_private_key=self.key_path, timeout=10, ttl=86400,
                        vapid_claims={"sub": os.getenv("YAMORI_VAPID_SUB", "mailto:admin@example.com")})
                sent += 1
            except WebPushException as e:
                status = getattr(e.response, "status_code", None)
                if status in (404, 410):  # 端末側で登録が消えた
                    self.store.remove_subscription(sub["endpoint"])
                else:
                    log.warning("プッシュ通知に失敗しました: %s", status)
            except Exception as e:
                log.warning("プッシュ通知に失敗しました: %s", type(e).__name__)
        return sent
