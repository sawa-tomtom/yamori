import os
import secrets
import socket
from pathlib import Path

import uvicorn

from .app import create_app


def lan_address():
    """同じネットワークから見た、この PC の IP アドレス。分からなければ None。"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))  # 実際には何も送らない
            return s.getsockname()[0]
        except OSError:
            return None


def load_key(path):
    """合言葉を読む。なければ作る(本人だけが読める)。"""
    if path.exists() and (key := path.read_text().strip()):
        return key
    key = secrets.token_urlsafe(24)
    path.touch(mode=0o600)
    path.write_text(key)
    return key


def main():
    host = os.getenv("YAMORI_HOST", "127.0.0.1")
    port = int(os.getenv("YAMORI_PORT", "8000"))
    if host not in ("127.0.0.1", "localhost"):
        # ログインした端末を覚えておくための合言葉
        os.environ["YAMORI_KEY"] = load_key(Path(os.getenv("YAMORI_DB", "yamori.db")).with_suffix(".key"))
        if address := lan_address():
            print(f"スマホでは http://{address}:{port} を開いてください")
    # アクセス記録には合言葉が残るので出さない
    uvicorn.run(create_app(), host=host, port=port, access_log=False)


main()
