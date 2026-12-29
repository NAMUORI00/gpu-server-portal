"""How the web service listens. gunicorn finds this file by itself in the folder it starts in.

Without a certificate (certificate.py) nothing here counts, and the dashboard answers in plain HTTP as before. With one,
every visitor is answered as it speaks, HTTPS or plain HTTP, and web.py sends away who came over the network in plain
HTTP. What comes from the server itself may stay plain: an SSH tunnel, a proxy, the check after an update.
"""

import errno, ipaddress, logging, os, pathlib, socket, ssl, time

CERTIFICATE = pathlib.Path(os.environ.get("H200_CERTIFICATE", "/etc/h200-console/https/server.pem"))
# Seconds for a whole request, seconds for every piece of its answer, and the bytes of a piece.
ASKING, TAKING, PIECE = 5, 20, 65536
known, faulty = (None, None), None


class Visitor:
    """A visitor has some seconds to say what it wants and to take the answer. gunicorn itself would wait without an end.

    There are four threads, so four visitors that fall silent would stop the dashboard for everybody. A browser does
    that every day: it opens connections ahead that it may never use, or its PC goes to sleep in the middle of a page.
    Somebody who wants to stop the dashboard still can.
    """

    until = None

    def setblocking(self, wait):  # gunicorn calls it before every request.
        self.until = None
        self.settimeout(ASKING if wait else 0)

    def while_there(self, how, *what):
        try:
            return how(*what)
        except TimeoutError:
            self.shutdown(socket.SHUT_RDWR)  # Else gunicorn would wait once more, for the visitor to leave.
            raise ConnectionResetError(errno.ECONNRESET, "The visitor fell silent")

    def recv(self, *what):
        limit = self.gettimeout()
        if limit:  # gunicorn may have set a shorter one.
            self.until = self.until or time.monotonic() + ASKING
            self.settimeout(min(limit, max(0.001, self.until - time.monotonic())))
        return self.while_there(super().recv, *what)

    def sendall(self, data, *how):
        if self.gettimeout():
            self.settimeout(TAKING)
        for start in range(0, len(data), PIECE):
            self.while_there(super().sendall, data[start:start + PIECE], *how)


class Encrypted(Visitor, ssl.SSLSocket):
    def do_handshake(self, *what):
        return self.while_there(super().do_handshake, *what)


class Plain(Visitor, socket.socket):
    def do_handshake(self):
        """gunicorn asks everybody for it once there is a certificate."""


def context():
    """The certificate as it is now: a new one counts from the next visitor on. While it cannot be read, the one before stays."""
    global known, faulty
    try:
        written = CERTIFICATE.stat().st_mtime_ns
        if known[0] != written:
            fresh = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            fresh.minimum_version = ssl.TLSVersion.TLSv1_2
            fresh.sslsocket_class = Encrypted
            fresh.load_cert_chain(CERTIFICATE)
            known, faulty = (written, fresh), None
    except OSError as fault:
        if not known[1]:
            raise
        if faulty != str(fault):  # Said once, but tried again for every visitor: the file may be in the middle of being written.
            faulty = str(fault)
            logging.getLogger("gunicorn.error").error("The new certificate cannot be used, the one before stays: %s", fault)
    return known[1]


class Door:
    @staticmethod
    def wrap_socket(sock, **how):
        """gunicorn brings every new connection here when its first byte has come."""
        sock.settimeout(ASKING)
        if sock.recv(1, socket.MSG_PEEK) == b"\x16":  # Every encrypted connection begins with it.
            return context().wrap_socket(sock, **how)
        plain = Plain(fileno=sock.detach())
        plain.settimeout(ASKING)
        return plain


def before_the_answer(worker, req):
    """gunicorn takes every request for an encrypted one once there is a certificate. Only a proxy on this server knows better."""
    sock = req.unreader.sock
    here = sock.family == socket.AF_UNIX or ipaddress.ip_address(sock.getsockname()[0]).is_loopback
    proxy = here and any(name in worker.cfg.secure_scheme_headers for name, _ in req.headers)
    if isinstance(sock, Plain) and not proxy:
        req.scheme = "http"


if CERTIFICATE.exists():
    context()  # One that cannot be read ends the start here. The dashboard never goes back to plain HTTP by itself.
    certfile = str(CERTIFICATE)
    raw_env = ["H200_HTTPS=1"]
    ssl_context = lambda conf, usual: Door
    pre_request = before_the_answer
