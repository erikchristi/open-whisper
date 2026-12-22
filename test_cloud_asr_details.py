"""Erkennung durch Mistral: Fälle, die der Schein-Anbieter aus conftest.py nicht nachstellen kann."""

import socket
import threading
import time

import numpy as np
import pytest

SECOND = np.zeros(16000, dtype=np.float32)


@pytest.mark.parametrize("part", ["Kopfzeilen", "Text"])
def test_dripping_reply_ends_at_deadline(part):
    """Der Server schickt alle 0,2 s ein Byte: Nach Ablauf der Frist wird trotzdem aufgegeben."""
    from flow import cloud_asr

    def drip():
        client, _ = server.accept()
        with client:
            client.recv(65536)
            client.sendall(b"HTTP/1.1 200 OK\r\nX-Lang: " if part == "Kopfzeilen" else b"HTTP/1.1 200 OK\r\n\r\n{")
            try:
                for _ in range(40):
                    client.sendall(b" ")
                    time.sleep(0.2)
            except OSError:
                pass  # aufgelegt, so soll es sein

    with socket.create_server(("127.0.0.1", 0)) as server:
        thread = threading.Thread(target=drip, daemon=True)
        thread.start()
        started = time.monotonic()
        with pytest.raises(cloud_asr.CloudError, match="keine Antwort"):
            cloud_asr.transcribe(SECOND, 16000, "sk-test", url=f"http://127.0.0.1:{server.getsockname()[1]}/v1", timeout=1)
        assert time.monotonic() - started < 2.5
        thread.join(2)
        assert not thread.is_alive(), "Die Verbindung blieb offen"


@pytest.mark.parametrize("url, reason", [
    ("http://93.184.216.34/v1", "https"), ("ftp://127.0.0.1/v1", "Adresse"), ("", "Adresse"), ("https://", "Adresse"),
])
def test_key_never_goes_to_unsafe_address(monkeypatch, url, reason):
    """Unverschlüsselt nur im eigenen Netz. Die Verbindung selbst gelingt hier (Attrappe), es darf
    aber kein Byte darüber gehen."""
    from flow import cloud_asr

    class Peer:
        sent = b""

        def getpeername(self):
            return "93.184.216.34", 80

        def sendall(self, data):
            Peer.sent += bytes(data)

        def close(self, *args):
            pass

        settimeout = setsockopt = shutdown = close

    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: Peer())
    with pytest.raises(cloud_asr.CloudError, match=reason):
        cloud_asr.transcribe(SECOND, 16000, "sk-test", url=url, timeout=1)
    assert Peer.sent == b""
