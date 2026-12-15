"""Offline check of the DSM HTTPS opener: proxies are never used, a self-signed certificate requires an explicitly
verified pin, a different certificate is refused, and `nas trust --reset` forgets it. Needs the `openssl` binary to
make test certificates; skipped without it."""
import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import _env

from nas import cli, config
from nas.backends import PasswordBackend, PinMismatch, PinUntrusted, check_pin, load_pins, make_opener, save_pins
from nas.errors import NasError

for settings in ({}, {"known_certs_file": ""}, {"known_certs_file": " \t"},
                 {"known_certs_file": None}, {"known_certs_file": 123}, {"known_certs_file": "a\0b"}):
    try:
        make_opener({"tls": settings})
    except NasError as e:
        assert "tls.known_certs_file" in str(e), e
    else:
        raise AssertionError("pin mode accepted an invalid trust file setting")
make_opener({"tls": {"verify": True, "known_certs_file": ""}})

# direct callers cannot bypass the password-origin validation in config.load()
try:
    PasswordBackend(["http://192.0.2.10:5000"], cfg=config.get(), use_cache=False)
except NasError as e:
    assert "HTTPS" in str(e), str(e)
else:
    raise AssertionError("PasswordBackend accepted an HTTP origin")
for unsafe_origin in ("https://user:pw@nas.example:5001", "https://nas.example:5001/webman",
                      "https://nas.example\\@evil.example:5001"):
    try:
        PasswordBackend([unsafe_origin], cfg=config.get(), use_cache=False)
    except NasError:
        pass
    else:
        raise AssertionError(f"PasswordBackend accepted an unsafe origin: {unsafe_origin!r}")
assert PasswordBackend(["https://192.168.1.10:5001/", "HTTPS://[2001:db8::10]:5001/"],
                       cfg=config.get(), use_cache=False).origins == [
                           "https://192.168.1.10:5001", "HTTPS://[2001:db8::10]:5001"]

# unit: first use reports the complete fingerprint without recording it
pins = os.path.join(_env.TMP, "pins-unit.json")
_env.use_config({"tls": {"known_certs_file": pins}})
fp_a = "2e46640a0e60feabc10b66cf4a2c8964983d3a821ed4f82d37c01b63d7409fc2"
try:
    check_pin(pins, "https://192.0.2.10:5001", b"cert-A")
    raise AssertionError("unknown certificate accepted")
except PinUntrusted as e:
    assert e.origin == "https://192.0.2.10:5001" and e.sha256 == fp_a, e
    assert fp_a in str(e) and "nas trust --add" in str(e), e
assert load_pins(pins) == {} and not os.path.exists(pins), "unknown certificate was persisted"

# a legacy TOFU pin has no independent-verification provenance and must be confirmed again
save_pins(pins, {"https://192.0.2.10:5001": {"sha256": fp_a, "first_seen": "legacy"}})
try:
    check_pin(pins, "https://192.0.2.10:5001", b"cert-A")
    raise AssertionError("legacy TOFU pin accepted as independently verified")
except PinUntrusted as e:
    assert e.sha256 == fp_a and "independently trusted" in str(e)

# an explicitly verified matching pin passes, while a changed certificate is refused
assert cli.main(["trust", "--add", "https://192.0.2.10:5001", "--sha256", fp_a]) == 0
stored = load_pins(pins)["https://192.0.2.10:5001"]
assert stored["sha256"] == fp_a and stored["verified"] is True and stored["verified_at"]
check_pin(pins, "https://192.0.2.10:5001", b"cert-A")

# the common colon-separated display format is accepted and normalized
colon_fp = ":".join(fp_a[i:i + 2] for i in range(0, len(fp_a), 2)).upper()
try:
    check_pin(pins, "https://192.0.2.11:5001", b"cert-A")
    raise AssertionError("a pin for one origin trusted the same certificate at another origin")
except PinUntrusted:
    pass
assert cli.main(["trust", "--add", "https://192.0.2.11:5001", "--sha256", colon_fp]) == 0
assert load_pins(pins)["https://192.0.2.11:5001"]["sha256"] == fp_a
pins_with_legacy = load_pins(pins)
pins_with_legacy["https://192.0.2.13:5001"] = {"sha256": "f" * 64, "first_seen": "legacy-time"}
save_pins(pins, pins_with_legacy)
trust_lines, _ = cli.trust_cmd(cli.parse_args(["trust"]))
assert any("verified at" in line for line in trust_lines)
assert any("unverified legacy pin, first seen legacy-time" in line for line in trust_lines)
assert all("None" not in line for line in trust_lines)

# a different fingerprint cannot silently overwrite an independently verified pin
before_pin = dict(load_pins(pins)["https://192.0.2.10:5001"])
assert cli.main(["trust", "--add", "https://192.0.2.10:5001", "--sha256", "0" * 64]) == 1
assert load_pins(pins)["https://192.0.2.10:5001"] == before_pin
assert cli.main(["trust", "--add", "https://192.0.2.10:5001", "--sha256", fp_a]) == 0
assert load_pins(pins)["https://192.0.2.10:5001"] == before_pin, "idempotent add rewrote the pin"
for bad_args in (["trust", "--add", "https://192.0.2.12:5001"],
                 ["trust", "--add", "https://192.0.2.12:5001", "--sha256", "a" * 63],
                 ["trust", "--add", "http://192.0.2.12:5000", "--sha256", fp_a],
                 ["trust", "--sha256", fp_a]):
    assert cli.main(bad_args) == 1, bad_args
assert "https://192.0.2.12:5001" not in load_pins(pins)
try:
    check_pin(pins, "https://192.0.2.10:5001", b"cert-B")
    raise AssertionError("changed certificate accepted")
except PinMismatch as e:
    assert e.exit_code == 7 and "nas trust --reset https://192.0.2.10:5001" in str(e)
assert oct(os.stat(pins).st_mode & 0o777) == "0o600"

if not shutil.which("openssl"):
    print(f"tls checks ok, server part skipped: no openssl (python {sys.version.split()[0]})")
    sys.exit(0)


def make_cert(name):
    crt, key = os.path.join(_env.TMP, name + ".crt"), os.path.join(_env.TMP, name + ".key")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=nas-test",
                    "-keyout", key, "-out", crt], check=True, capture_output=True)
    return crt, key


BLOB = bytes(range(256)) * 4096  # 1 MiB of binary
REQUESTS = []


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        REQUESTS.append(self.path)
        if "SYNO.FileStation.Download" in self.path:
            missing = "nope" in self.path
            body = b'{"error":{"code":408},"success":false}' if missing else BLOB
            self.send_response(200)
            self.send_header("Content-Type", "application/json" if missing else "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/renew-test") and ("id=fresh" not in (self.headers.get("Cookie") or "")
                                                     or "always" in self.path):
            body = b'{"error":{"code":119},"success":false}'  # DSM dropped the session
        else:
            body = json.dumps({"success": True, "data": {"ok": 1}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class ExpectedResetHTTPServer(HTTPServer):
    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], ConnectionResetError):
            return
        super().handle_error(request, client_address)


def serve(cert):
    srv = ExpectedResetHTTPServer(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(*cert)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


pins = os.path.join(_env.TMP, "known-certs.json")
_env.use_config({"tls": {"known_certs_file": pins}})
os.environ["HTTPS_PROXY"] = os.environ["https_proxy"] = "http://127.0.0.1:9"  # nothing listens there
os.environ["ALL_PROXY"] = "http://127.0.0.1:9"
srv = serve(make_cert("a"))
origin = f"https://127.0.0.1:{srv.server_port}"
b = PasswordBackend([origin], cfg=config.get(), use_cache=False)
try:
    b._send(__import__("urllib.request").request.Request(origin + "/x"), 5)
    raise AssertionError("unknown server certificate accepted")
except PinUntrusted as e:
    assert e.origin == origin and len(e.sha256) == 64
    candidate_fp = e.sha256
assert REQUESTS == [] and load_pins(pins) == {}, "unknown certificate reached HTTP or was persisted"
assert cli.main(["trust", "--add", origin, "--sha256", candidate_fp]) == 0
assert b._send(__import__("urllib.request").request.Request(origin + "/x"), 5)["success"], "explicit pin, no proxy"
assert list(load_pins(pins)) == [origin]
assert b._send(__import__("urllib.request").request.Request(origin + "/x"), 5)["success"], "same certificate"
srv.shutdown()
srv.server_close()

srv2 = serve(make_cert("b"))  # another certificate on the same origin
origin2 = f"https://127.0.0.1:{srv2.server_port}"
pins_data = load_pins(pins)
pins_data[origin2] = pins_data.pop(origin)  # pretend the first certificate belonged to this origin
json.dump(pins_data, open(pins, "w"))
b2 = PasswordBackend([origin2], cfg=config.get(), use_cache=False)
try:
    b2._send(__import__("urllib.request").request.Request(origin2 + "/x"), 5)
    raise AssertionError("changed certificate accepted")
except NasError as e:
    assert "changed" in str(e) and "nas trust --reset" in str(e), e
assert cli.main(["trust", "--reset", origin2]) == 0 and origin2 not in load_pins(pins)
try:
    b2._send(__import__("urllib.request").request.Request(origin2 + "/x"), 5)
    raise AssertionError("certificate was automatically trusted again after reset")
except PinUntrusted as e:
    replacement_fp = e.sha256
assert cli.main(["trust", "--add", origin2, "--sha256", replacement_fp]) == 0
# binary File Station download (incident rescue pulls captures with it): exact bytes, mode 600, no overwrite
b2._sid = "sid"
dl = os.path.join(_env.TMP, "dl.bin")
assert b2.download_to("/share/map-1000-2000.bin", dl) == len(BLOB) and open(dl, "rb").read() == BLOB
assert oct(os.stat(dl).st_mode & 0o777) == "0o600"
for path, target in (("/share/map.bin", dl), ("/share/nope.bin", dl + "2")):
    try:
        b2.download_to(path, target)
        raise AssertionError("download overwrote a file or accepted an error answer")
    except (FileExistsError, NasError):
        pass
assert not os.path.exists(dl + "2")
# http_raw (package pages, File Station download URL): DSM's 119 is followed by one new login and one retry
renews = []


def fake_renew(code):
    renews.append(code)
    b2._sid = "fresh"


b2._renew, b2.session_kind, b2._sid = fake_renew, "login", "dropped"
st, _h, body, _c = b2.http_raw("/renew-test")
assert st == 200 and json.loads(body)["success"] and renews == [119], (body, renews)
renews.clear()
st, _h, body, _c = b2.http_raw("/renew-test/always")
assert json.loads(body)["error"]["code"] == 119 and renews == [119], "renewed once, not in a loop"
renews.clear()
b2.http_raw("/x")
assert renews == [], "no renewal on a good answer"
# tls.verify true: the system CAs decide, and a self-signed certificate fails
_env.use_config({"tls": {"verify": True, "known_certs_file": pins}})
try:
    make_opener(config.get()).open(origin2 + "/x", timeout=5)
    raise AssertionError("self-signed certificate accepted with tls.verify")
except Exception as e:
    assert "CERTIFICATE_VERIFY_FAILED" in str(e) or "certificate verify failed" in str(e), e
srv2.shutdown()
print(f"tls checks ok (python {sys.version.split()[0]})")
