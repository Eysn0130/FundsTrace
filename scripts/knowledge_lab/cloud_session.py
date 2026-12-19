"""One private acceptance session. Only the public handoff and ciphertext touch disk."""
from pathlib import Path
import hashlib
import json
import os
import re
import secrets
import ssl
import http.client
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from runtime import ROOT, check_target, write


class Remote:
    """Only the host provider ever sees the key. No redirection or HTTP proxy."""
    name = "deepseek-flash"
    calls = 0
    consumed = 0

    def __init__(self, value):
        self._authorization = "Bearer " + value
        self.context = ssl.create_default_context()

    def send(self, method, path, body=None):
        if (method, path) not in (("GET", "/models"), ("POST", "/chat/completions")):
            raise ValueError("Unsupported API path")
        if body:
            if (self._authorization[7:].encode() in body or re.search(
                rb"(?i)bearer [a-z0-9_-]{16,}|[?&](?:sig|token|api_key)=|[a-z]:\\\\users\\\\|sk-[a-z0-9]{24,}", body)):
                raise ValueError("Private values rejected")
            if self.calls >= 60 or self.consumed >= 150000 or len(body) > 50000:
                raise ValueError("Synthetic API trial limit")
            self.calls += 1
        conn = http.client.HTTPSConnection("api.deepseek.com", 443, context=self.context, timeout=150)
        try:
            conn.request(method, path, body, {"Authorization": self._authorization,
                         "Content-Type": "application/json", "Accept": "application/json"})
            return conn, conn.getresponse()
        except BaseException:
            conn.close()
            raise

    def check(self):
        connection, res = self.send("GET", "/models")
        try:
            report = {"status": res.status, "service": "api.deepseek.com", "provider": self.name}
            if res.status == 200:
                ids = [m["id"] for m in json.loads(res.read())["data"]]
                report["flash"] = self.name in ids
                report["pro"] = "deepseek-v4-pro" in ids
        finally:
            connection.close()
        write(ROOT / "logs/cloud-check.json", report)
        print("API check", report, flush=True)
        return report.get("flash", False)


def receive():
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    public = rsa_key.public_key().public_bytes(serialization.Encoding.PEM,
                                                 serialization.PublicFormat.SubjectPublicKeyInfo)
    ticket = secrets.token_hex(6)
    subject = hashlib.sha256(public).hexdigest()
    write(ROOT / "logs/transfer-public.json", {"ticket": ticket, "public": public.decode(), "fingerprint": subject})
    encrypted = ROOT.parent / "Downloads" / ("kb-" + ticket + ".bin")
    print("One-time receiver", ticket, "public SHA256", subject, flush=True)
    for _ in range(900):
        if encrypted.is_file() and encrypted.stat().st_size == 384:
            packet = encrypted.read_bytes()
            payload = rsa_key.decrypt(packet, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                      algorithm=hashes.SHA256(), label=ticket.encode()))
            if not re.fullmatch(rb"sk-[A-Za-z0-9_-]{20,120}", payload):
                raise ValueError("Unexpected input")
            return Remote(payload.decode("ascii"))
        time.sleep(1)
    raise TimeoutError("Expired one-time receiver")


if __name__ == "__main__":
    check_target()
    try:
        if sys.argv[1:] == ["--prompt"]:
            import getpass
            if not sys.stdin.isatty():
                raise ValueError("Interactive console required")
            remote = Remote(getpass.getpass("DeepSeek API key (temporary): ").strip())
        elif len(sys.argv) == 1:
            remote = receive()
        else:
            raise ValueError("Unknown mode")
        if not remote.check():
            raise RuntimeError("Requested model is unavailable")
        import cloud_run
        cloud_run.run(remote)
    except BaseException as failure:
        # Intentionally never print HTTP bodies, request objects, or environment variables.
        print("Stopped:", type(failure).__name__, flush=True)
        raise SystemExit(1)
