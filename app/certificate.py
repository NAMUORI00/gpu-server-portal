#!/usr/bin/env python3
"""The certificate with which the dashboard speaks HTTPS on the network (docs/HTTPS.md).

    sudo python3 /opt/h200-console/app/certificate.py

No public authority vouches for the private address of a server, so this one has an authority of its own, which every
PC is told to trust once. That is safe to ask for: the authority can vouch for the names of this dashboard only.
gunicorn.conf.py reads the certificate. The broker renews it in time (start), and the PCs notice nothing.
"""

import grp, ipaddress, logging, os, pathlib, re, socket, ssl, subprocess, tempfile, threading, time

HOME = pathlib.Path("/etc/h200-console/https")
# For the PCs, in a folder from which every account of the server can copy it. The rest is for this server alone.
PUBLIC = pathlib.Path("/opt/h200-console/gpu-server-ca.crt")
SERVICE = "h200-console-web.service"
# Days: the authority, a certificate, and how long before its end a new one is made. Browsers and Apple's systems refuse long ones.
AUTHORITY, CERTIFICATE, EARLY = 3650, 397, 60
# Both count from a day ago, or a PC whose clock is a little behind would refuse a new one.
BEHIND = 1


def openssl(*words):
    done = subprocess.run(["openssl", *map(str, words)], capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError("openssl %s: %s" % (words[0], done.stderr.strip()))
    return done.stdout


def counts(certificate, days):
    """Whether a PC takes it, now and in so many days. One that was made while the clock was ahead does not count yet."""
    verify = lambda day: ["openssl", "verify", "-attime", str(int(time.time()) + day * 86400), "-CAfile", HOME / "ca.crt", certificate]
    return not any(subprocess.run(verify(day), capture_output=True).returncode for day in (0, days))


def is_address(name):
    try:
        return bool(ipaddress.ip_address(name))
    except ValueError:
        return False


def rules(names, folder):
    """Both kinds in the words of openssl: the authority with the names it may vouch for, the dashboard with its names."""
    found = dict(IP=[name for name in names if is_address(name)], DNS=[name for name in names if not is_address(name)])
    # A kind of name without a limit would be free. These two are never anybody's name.
    limits = dict(IP=["%s/%s" % (name, ipaddress.ip_network(name).netmask) for name in found["IP"] or ["0.0.0.0"]], DNS=found["DNS"] or ["invalid"])
    lines = lambda start, kinds: "\n".join("%s%s.%d = %s" % (start, kind, n, name) for kind in kinds for n, name in enumerate(kinds[kind]))
    return f"""
[req]
distinguished_name = none
[none]
[ca]
default_ca = book
[book]
database = {folder}/book
serial = {folder}/serial
new_certs_dir = {folder}
default_md = sha256
policy = subject
[subject]
commonName = optional
organizationName = optional
[authority]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
nameConstraints = critical, @limits
[limits]
{lines("permitted;", limits)}
[server]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
subjectAltName = @names
[names]
{lines("", found)}
"""


def sign(kind, names, days, subject, *by):
    """A new key and its certificate. `by`: the authority, or nothing for the authority itself."""
    with tempfile.TemporaryDirectory(dir=HOME) as folder:
        config, key, request, certificate = (pathlib.Path(folder, name) for name in ("rules", "key", "request", "certificate"))
        config.write_text(rules(names, folder))
        pathlib.Path(folder, "book").touch()  # openssl keeps one of what it signs. Nobody reads this one.
        openssl("req", "-new", "-config", config, "-subj", subject, "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-noenc", "-keyout", key, "-out", request)
        since, until = (time.strftime("%Y%m%d%H%M%SZ", time.gmtime(time.time() + day * 86400)) for day in (-BEHIND, days - BEHIND))
        openssl("ca", "-batch", "-notext", "-config", config, "-extensions", kind, *(by or ("-selfsign", "-keyfile", key)), "-rand_serial",
                "-startdate", since, "-enddate", until, "-in", request, "-out", certificate)
        # Fails for a name that the authority may not vouch for.
        openssl("verify", "-x509_strict", "-CAfile", HOME / "ca.crt" if by else certificate, certificate)
        return certificate.read_text(), key.read_text()


def put(path, text, mode, group=0):
    """Whoever reads the file meanwhile gets the old one or the new one, never a part."""
    new = path.with_name(path.name + ".new")
    new.unlink(missing_ok=True)
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.chown(new, 0, group)
    os.chmod(new, mode)
    new.replace(path)


def issue():
    """A certificate for the web service. It takes the place of the old one without a restart (gunicorn.conf.py)."""
    names = (HOME / "names").read_text().split()
    # No common name (CN): Windows would take it for one more name of the server, for which the authority may not vouch.
    certificate, key = sign("server", names, CERTIFICATE, "/O=GPU Server Portal", "-cert", HOME / "ca.crt", "-keyfile", HOME / "ca.key")
    put(HOME / "server.pem", certificate + key, 0o640, grp.getgrnam("h200-console").gr_gid)


def make(names):
    """A certificate for these names. True: it comes from a new authority, and every PC has to be told."""
    HOME.mkdir(exist_ok=True)
    os.chown(HOME, 0, grp.getgrnam("h200-console").gr_gid)
    os.chmod(HOME, 0o750)
    if not (HOME / "names").exists() or not set(names) <= set((HOME / "names").read_text().split()) or not counts(HOME / "ca.crt", CERTIFICATE):
        certificate, key = sign("authority", names, AUTHORITY, "/CN=GPU Server Portal " + names[0][:40])
        (HOME / "names").unlink(missing_ok=True)  # It is written last. If this is broken off, the next time makes all of it again.
        put(HOME / "ca.crt", certificate, 0o644)
        put(HOME / "ca.key", key, 0o600)
        put(HOME / "names", "\n".join(names) + "\n", 0o644)
    issue()
    authority = (HOME / "ca.crt").read_text()
    told = PUBLIC.exists() and PUBLIC.read_text() == authority
    put(PUBLIC, authority, 0o644)
    return not told


def renew():
    """A new certificate when the old one ends soon. One that somebody else signed has no authority here and is left alone."""
    if not (HOME / "ca.key").exists() or counts(HOME / "server.pem", EARLY):
        return False
    issue()
    return True


def look_daily():
    while True:
        try:
            if renew():
                logging.warning("The certificate of the dashboard was renewed")
        except Exception:
            logging.exception("The certificate of the dashboard was not renewed")
        time.sleep(86400)


def start():
    threading.Thread(target=look_daily, daemon=True, name="orvia-certificate").start()


def service():
    """The names the dashboard answers to on the network, and where, as its service is started."""
    shown = subprocess.run(["systemctl", "show", SERVICE, "-p", "Environment", "-p", "ExecStart"], check=True, capture_output=True, text=True).stdout
    here = lambda name: name == "localhost" or is_address(name) and ipaddress.ip_address(name).is_loopback
    hosts = re.search(r"H200_TRUSTED_HOSTS=([^\s\"]+)", shown)
    names = [name for name in (hosts[1] if hosts else "").split(",") if name and not here(name)]
    places = [(host, int(port)) for host, port in re.findall(r"--bind[ =](\S+):(\d+)", shown) if not here(host)]
    return names, places


def speaks_https(name, place):
    """Whether a PC that trusts the authority gets the dashboard there."""
    try:
        trusting = ssl.create_default_context(cafile=str(HOME / "ca.crt"))
        with socket.create_connection(place, timeout=5) as wire, trusting.wrap_socket(wire, server_hostname=name) as visitor:
            visitor.sendall(("GET /healthz HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n" % name).encode())
            return visitor.recv(64).startswith(b"HTTP/1.1 200 ")
    except OSError:
        return False


def steps(name, port):
    number = openssl("x509", "-noout", "-fingerprint", "-sha1", "-in", HOME / "ca.crt").strip().split("=")[1].replace(":", "")
    return f"""
The dashboard speaks HTTPS: https://{name}:{port}

On every PC, once, before it opens that address:
  1. Copy the certificate:  scp <account>@{name}:{PUBLIC} .
  2. On Windows:            certutil -user -addstore Root {PUBLIC.name}
     The window that opens has to show this number:
     {" ".join(re.findall(".{8}", number))}
Other systems and the way back: docs/HTTPS.md"""


def main():
    if os.geteuid():
        raise SystemExit("Run with sudo.")
    names, places = service()
    if not names or not places:
        raise SystemExit("The dashboard can be reached from this server only, and an SSH tunnel is encrypted already. Nothing was changed.")
    if wrong := [name for name in names if not is_address(name) and not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?", name)]:
        raise SystemExit("No certificate can be made for %s. H200_TRUSTED_HOSTS needs whole names. Nothing was changed." % ", ".join(wrong))
    if (HOME / "server.pem").exists() and not (HOME / "ca.key").exists():
        raise SystemExit("The certificate in %s was made by somebody else. Nothing was changed." % HOME)
    print("A new authority was made. Every PC has to be told, also one that was told of an earlier one." if make(names) else "The certificate was renewed. A PC that was told before needs nothing.")
    ready = lambda: all(speaks_https(name, places[0]) for name in names)
    if not ready():
        # Only the pages start again. The broker, its work and all containers run on.
        # After a certificate with which the service kept failing, systemd would refuse the start until it forgets that.
        subprocess.run(["systemctl", "reset-failed", SERVICE], capture_output=True)
        subprocess.run(["systemctl", "restart", SERVICE])
        until = time.monotonic() + 30
        while not ready():
            if time.monotonic() > until:
                raise SystemExit("The dashboard does not answer in HTTPS. The reason: sudo journalctl -u %s\nThe way back: docs/HTTPS.md" % SERVICE)
            time.sleep(0.5)
    print(steps(names[0], places[0][1]))


if __name__ == "__main__":
    main()
