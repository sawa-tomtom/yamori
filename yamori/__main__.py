import os
import secrets
import socket
from pathlib import Path

import qrcode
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
    if host not in ("127.0.0.1", "localhost") and not os.getenv("YAMORI_PASSWORD"):
        key = load_key(Path(os.getenv("YAMORI_DB", "yamori.db")).with_suffix(".key"))
        os.environ["YAMORI_KEY"] = key
        if address := lan_address():
            url = f"http://{address}:{port}/?key={key}"
            code = qrcode.QRCode(border=2)
            code.add_data(url)
            code.print_ascii(invert=True)
            print("スマホのカメラで上のQRコードを読むと開けます(最初の1回と、IPが変わった時)")
            print("このQRコードは人に見せないでください")
    # アクセス記録には合言葉が残るので出さない
    uvicorn.run(create_app(), host=host, port=port, access_log=False)


main()
