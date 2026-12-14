"""Verified HTTPS transport built on Art Matrix's cooperative fetcher."""

import binascii
import errno
import socket
import time
import tls

from fetch import AsyncFetch, resolve

ical = __import__(__name__.rsplit("/", 1)[0] + "/ical")

CA_FILE = "/lib/plugins/wall_calendar/cacert.pem"
REFRESH_MS = 5 * 60 * 1000
RETRY_MS = 30 * 1000
MAX_BYTES = 32 * 1024 * 1024
REQUEST_HEADERS = {
    "Accept": "text/calendar, */*;q=0.5",
    "Accept-Encoding": "identity",
    "Connection": "close",
}
REDIRECTS = (301, 302, 303, 307, 308)
_context = None


def parse_url(url):
    value = url.strip().partition("#")[0]
    scheme, _, rest = value.partition("://")
    if scheme.lower() not in ("https", "webcal") or len(value) > 2048:
        raise ValueError("Use an HTTPS or webcal calendar URL")
    if not rest or any(ord(char) <= 32 or ord(char) > 126 or char == "\\" for char in rest):
        raise ValueError("Invalid calendar URL")
    boundary = len(rest)
    for separator in ("/", "?"):
        index = rest.find(separator)
        if index >= 0:
            boundary = min(boundary, index)
    host, _, port = rest[:boundary].partition(":")
    host = host.lower()
    allowed = "abcdefghijklmnopqrstuvwxyz0123456789-."
    if not host or any(char not in allowed for char in host) or not all(host.split(".")):
        raise ValueError("Invalid calendar host")
    if port and not port.isdigit():
        raise ValueError("Invalid calendar port")
    port = int(port) if port else 443
    if not 1 <= port <= 65535:
        raise ValueError("Invalid calendar port")
    path = rest[boundary:]
    if not path.startswith("/"):
        path = "/" + path
    return host, port, path


def _redirect(endpoint, location):
    if location.startswith("//"):
        return parse_url("https:" + location)
    if "://" in location:
        if not location.lower().startswith("https://"):
            raise ValueError("Calendar redirect requires HTTPS")
        return parse_url(location)
    host, port, current = endpoint
    origin = "https://%s:%d" % (host, port)
    if location.startswith("/"):
        return parse_url(origin + location)
    current = current.partition("?")[0]
    if location.startswith("?"):
        return parse_url(origin + current + location)
    return parse_url(origin + current.rsplit("/", 1)[0] + "/" + location)


def _tls_context():
    global _context
    if _context is None:
        context = tls.SSLContext(tls.PROTOCOL_TLS_CLIENT)
        context.verify_mode = tls.CERT_REQUIRED
        # Art Matrix's mbedTLS build accepts individual DER certificates.
        # Loading them separately also keeps an unsupported root from
        # rejecting the rest of the bundle.
        load = context.load_verify_locations
        positional = False
        accepted = 0
        certificate = None
        with open(CA_FILE, "rb") as file:
            for line in file:
                line = line.strip()
                if line == b"-----BEGIN CERTIFICATE-----":
                    certificate = []
                elif certificate is not None and line == b"-----END CERTIFICATE-----":
                    der = binascii.a2b_base64(b"".join(certificate))
                    certificate = None
                    try:
                        if positional:
                            load(der)
                        else:
                            try:
                                load(cadata=der)
                            except TypeError:
                                positional = True
                                load(der)
                    except ValueError:
                        continue
                    accepted += 1
                elif certificate is not None:
                    certificate.append(line)
        if not accepted:
            raise ValueError("No supported calendar trust roots")
        _context = context
    return _context


class VerifiedFetch(AsyncFetch):
    def _connect(self):
        # AsyncFetch's default TLS context has verification disabled.
        context = _tls_context()
        family, kind, protocol, _, address = resolve(self._host, self._port)
        sock = socket.socket(family, kind, protocol)
        try:
            sock.setblocking(False)
            try:
                sock.connect(address)
            except OSError as error:
                if error.args[0] != errno.EINPROGRESS:
                    raise
            self._sock = context.wrap_socket(
                sock, server_hostname=self._host, do_handshake_on_connect=False
            )
        except Exception:
            sock.close()
            raise
        yield


class CalendarFetch(VerifiedFetch):
    def __init__(self, host, port, day):
        super().__init__(host, port=port, max_bytes=MAX_BYTES)
        self.reader = ical.CalendarReader(day)

    def _recv(self, stream, want):
        if self._buffer_len >= MAX_BYTES:
            # On a close-delimited response, a final empty read can follow a
            # body of exactly MAX_BYTES.
            length = self._sock.readinto(AsyncFetch.buffer, 1)
            if length:
                raise ValueError("Calendar feed too large")
            return length
        return super()._recv(stream, min(want, MAX_BYTES - self._buffer_len))

    def _fetch_to_stream(self):
        self._extend_deadline()
        self._budget_reset()
        self._buffer_len = 0
        try:
            yield from self._http_fetch()
            if self.http_status != 200:
                return
            if self._content_length > MAX_BYTES:
                raise ValueError("Calendar feed too large")
            if self._response_header("Content-Encoding", "").lower() not in ("", "identity"):
                raise ValueError("Unsupported calendar encoding")
            if self._chunked:
                yield from self._read_chunked(self.reader)
            elif self._read_to_close:
                yield from self._read_body(self.reader, None)
            elif self._content_length:
                yield from self._read_body(self.reader, self._content_length)
        finally:
            self._close_socket()


class CalendarFeed:
    def __init__(self, url):
        self.source = parse_url(url)
        self.endpoint = self.source
        self.request = None
        self.due = None
        self.redirects = 0
        self.status = "Connecting"

    def _close(self):
        if self.request is not None:
            self.request.reset()
            self.request = None

    def _complete(self):
        request = self.request
        self._close()
        if request.http_status in REDIRECTS:
            location = self._header(request, "location")
            if not location or self.redirects >= 3:
                raise ValueError("Invalid calendar redirect")
            self.endpoint = _redirect(self.endpoint, location)
            self.redirects += 1
            return None
        if request.http_status != 200:
            raise ValueError("Calendar HTTP error")
        return request.reader.finish()

    @staticmethod
    def _header(request, name):
        for key, value in request.http_response_headers.items():
            if key.lower() == name:
                return value.strip()
        return ""

    def _schedule(self, delay, status):
        self._close()
        self.endpoint = self.source
        self.redirects = 0
        self.due = time.ticks_add(time.ticks_ms(), delay)
        self.status = status

    def synced(self):
        self._schedule(REFRESH_MS, "")

    def failed(self):
        self._schedule(RETRY_MS, "Sync failed")

    def update(self, online, day):
        if not online:
            if self.request is not None or self.status != "Offline":
                self._close()
                self.endpoint = self.source
                self.redirects = 0
                self.due = None
                self.status = "Offline"
            return None
        now = time.ticks_ms()
        if self.due is not None and time.ticks_diff(now, self.due) < 0:
            return None
        try:
            if self.request is None:
                host, port, path = self.endpoint
                self.request = CalendarFetch(host, port, day)
                self.request.on_error(lambda _request: True)
                self.request.fetch(path, headers=REQUEST_HEADERS)
                if self.status == "Offline":
                    self.status = "Connecting"
            state = self.request.update()
            if state in (AsyncFetch.DONE, AsyncFetch.ERROR):
                return self._complete()
        except (OSError, ValueError, MemoryError):
            self.failed()
        return None
