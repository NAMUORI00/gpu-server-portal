"""What each account of a shared container sends and receives.

The container has one count for everybody in it (telemetry.network). The kernel also counts every TCP
connection by itself and knows whose it is, so what an account used is the sum of its connections.
They are only read, the way `ss` reads them: nothing is started, set or changed in a container, and
neither addresses nor contents are kept.

What belongs to no account stays out: connections of the system, everything that is not TCP, what was
opened and closed between two looks, and sign-ins that were over at once. The accounts together can so be
less than their container.
"""

import ctypes
import errno
import logging
import os
import pathlib
import socket
import struct
import time

import gpu_usage

LOOK = 0.5  # Seconds between two looks at a container.
QUIET = 30  # Its connections are read at least this often, however little goes on.
LATER = 60  # Seconds until a container is tried again that could not be read.
LITTLE = 10**6  # So many bytes are not worth reading them, or searching at once whose they are.
SOON = 2  # Seconds that a connection of the system with so little lasts before it is searched whose it is.

PROC = pathlib.Path("/proc")
CGROUP = pathlib.Path("/sys/fs/cgroup")

# From linux/sched.h, netlink.h, sock_diag.h, inet_diag.h and tcp.h.
NEW_NETWORK = 0x40000000
SOCK_DIAG = 4
CLOSED = 0b101  # The groups that hear of every closed TCP connection, IPv4 and IPv6.
ERROR, DONE, BY_FAMILY = 2, 3, 20
REQUEST_DUMP = 0x301
OPEN = sum(1 << state for state in (1, 4, 5, 8, 9, 11))  # Established, and on the way to a close.
INFO = 2
ROOM = 33  # SO_RCVBUFFORCE. The usual way gives no more than the system's limit, often room for 300 messages.
HEAD = struct.Struct("=IHHII")
QUESTION = struct.Struct("=BBBBI48s")
ANSWER = struct.Struct("=4B2H16s16sI8s5I")
COUNTS = struct.Struct("=120xQQ")  # The bytes sent and confirmed, and the bytes received, in tcp_info.


def loops(family, here, there):
    """Whether a connection stays within its container, which does not count it either."""
    if family == socket.AF_INET:
        return here[0] == 127 or here[:4] == there[:4]
    return here == there or here == bytes(15) + b"\1" or (here[:12] == bytes(10) + b"\xff\xff" and here[12] == 127)


def connections(data):
    """What one message of the kernel says: (number of the question, connection or None at the end).

    A connection is (its own number, user ID, inode, bytes received, bytes sent). The number stays the
    same as long as it lives; a closed one has lost its user and its inode."""
    at = 0
    while at + HEAD.size <= len(data):
        length, kind, _, question, _ = HEAD.unpack_from(data, at)
        if length < HEAD.size:
            return
        body = data[at + HEAD.size : at + length]
        at += (length + 3) & ~3
        if kind in (ERROR, DONE) and body and struct.unpack_from("=i", body)[0]:
            raise OSError("the kernel answered with error %d" % -struct.unpack_from("=i", body)[0])
        if kind == DONE:
            yield question, None
        if kind != BY_FAMILY or len(body) < ANSWER.size:
            continue
        family, _, _, _, _, _, here, there, _, number, _, _, _, uid, inode = ANSWER.unpack_from(body)
        part = ANSWER.size
        while part + 4 <= len(body):
            size, name = struct.unpack_from("=HH", body, part)
            if size < 4:
                break
            if name == INFO and size >= 4 + COUNTS.size and not loops(family, here, there):
                sent, received = COUNTS.unpack_from(body, part + 4)
                yield question, (number, uid, inode, received, sent)
            part += (size + 3) & ~3


def listen(pid):
    """A socket in the network of a container that hears about its connections.

    Only this thread goes there, and only to open it."""
    enter = ctypes.CDLL(None, use_errno=True).setns
    with open("/proc/thread-self/ns/net") as home, open(PROC / str(int(pid)) / "ns/net") as container:
        if enter(container.fileno(), NEW_NETWORK):
            raise OSError("its network could not be entered, error %d" % ctypes.get_errno())
        try:
            wire = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, SOCK_DIAG)
        finally:
            if enter(home.fileno(), NEW_NETWORK):
                logging.critical("The network of the server was not found again. Accounts are not counted any more.")
                raise SystemExit
    wire.setsockopt(socket.SOL_SOCKET, ROOM, 2**20)
    wire.bind((0, CLOSED))
    wire.settimeout(5)
    return wire


def processes(pid, container):
    """The processes of a container, by its control group. Empty where that cannot be read."""
    try:
        lines = (PROC / str(pid) / "cgroup").read_text().splitlines()
        place = pathlib.PurePosixPath(next(l[3:] for l in lines if l.startswith("0::")))
        top = next(p for p in (place, *place.parents) if container in p.name)
        lists = (CGROUP / str(top).lstrip("/")).rglob("cgroup.procs")
        return [int(line) for path in lists for line in path.read_text().split()]
    except (OSError, ValueError, StopIteration):
        return []


class Container:
    """The connections of one shared container, added up per account since `since`."""

    def __init__(self, container, pid, accounts, wire):
        self.container, self.pid, self.accounts, self.wire = container, pid, accounts, wire
        self.since = round(time.time() * 1000)
        self.open = {}  # number: [name of the account or None, bytes received, bytes sent], as far as counted
        self.missing = {}  # number: looks in a row that did not list it, though it was not heard to be closed
        self.totals = {}
        self.question = 0
        self.looked = time.monotonic()
        # Number of a connection of the system: when it is searched whose it is, the wait after that, whether it carried much.
        self.nobody = {}
        self.look(first=True)

    def count(self, connection, first=False, closed=False):
        number, uid, _, received, sent = connection
        one = self.open.get(number)
        if one is None:
            if closed:
                return
            # What an old connection carried before the first look is from an earlier time.
            one = self.open[number] = [None, received, sent] if first else [None, 0, 0]
        one[0] = one[0] or self.accounts.get(uid)
        if one[0]:
            total = self.totals.setdefault(one[0], [0, 0])
            total[0] += max(0, received - one[1])
            total[1] += max(0, sent - one[2])
            one[1:] = received, sent
        if closed:
            del self.open[number]

    def message(self):
        while True:
            try:
                return connections(self.wire.recv(2**16))
            except OSError as error:
                if error.errno != errno.ENOBUFS:  # So many were closed at once that some were not heard of.
                    raise

    def hear(self):
        """The messages that wait: connections that were closed, with their last amounts."""
        self.wire.setblocking(False)
        try:
            while True:
                for _, connection in self.message():
                    if connection:
                        self.count(connection, closed=True)
        except BlockingIOError:
            pass
        finally:
            self.wire.settimeout(5)

    def look(self, first=False):
        """Adds what every connection carried since the last look."""
        self.hear()
        now, listed, nobody = time.monotonic(), set(), []
        for family in (socket.AF_INET, socket.AF_INET6):
            self.question += 1
            body = QUESTION.pack(family, socket.IPPROTO_TCP, 1 << (INFO - 1), 0, OPEN, bytes(48))
            self.wire.send(HEAD.pack(HEAD.size + len(body), BY_FAMILY, REQUEST_DUMP, self.question, 0) + body)
            answered = False
            while not answered:
                for question, connection in self.message():
                    if question != self.question:
                        if connection:
                            self.count(connection, closed=True)
                    elif connection is None:
                        answered = True
                    else:
                        self.count(connection, first)
                        listed.add(connection[0])
                        if connection[1] == 0 and not self.open[connection[0]][0]:
                            nobody.append(connection)
        self.search([c for c in nobody if c[0] in self.open], now)  # Some were closed while the others were read.
        self.looked = now
        # What is missing for long was closed without a word. Its last bytes are lost.
        self.missing = {number: self.missing.get(number, 0) + 1 for number in set(self.open) - listed}
        for number in [number for number, looks in self.missing.items() if looks > 20]:
            del self.open[number]

    def search(self, nobody, now):
        """Whose the connections of the system are: sshd opens one as root and hands it on at the sign-in
        to a process that runs as the account.

        It is searched when it has lasted for a while. After a vain search it waits twice as long for its next
        one, for example while a password is typed, and never keeps the search for another one waiting. As
        soon as it carried much it is searched once whatever the wait, because a copy can be over quickly."""
        waits, due = {}, set()
        for number, _, _, received, sent in nobody:
            at, wait, much = self.nobody.get(number, (self.looked + SOON, 0, False))
            carries = received + sent - sum(self.open[number][1:]) >= LITTLE
            if at <= now or carries and not much:
                due.add(number)
            waits[number] = at, wait, much or carries
        self.nobody = waits
        if not due:
            return
        holders = {}
        for pid in processes(self.pid, self.container):
            try:
                if not (PROC / str(pid) / "comm").read_text().startswith("sshd"):
                    continue
                who = gpu_usage.identity(pid, PROC)
                if not who or who[0] != self.container or who[1] not in self.accounts:
                    continue
                for handle in (PROC / str(pid) / "fd").iterdir():
                    target = os.readlink(handle)
                    if target.startswith("socket:["):
                        holders[int(target[8:-1])] = who[1]
            except (OSError, ValueError):
                continue
        for number, _, inode, *amounts in nobody:
            if inode in holders:
                self.count((number, holders[inode], inode, *amounts))
                del waits[number]
                continue
            at, wait, much = waits[number]
            if number in due:
                wait = min(60, max(LOOK, 2 * wait))
            waits[number] = max(at, now + wait), wait, much


class Watch:
    """Looks at every shared container again and again, in a thread of its own.

    `network` reads the counters of a whole container. While they hardly move, that is all that is read."""

    def __init__(self, network):
        self.network = network
        self.wanted = {}
        self.containers = {}
        self.seen = {}  # container: (when its connections were last read, its counters then)
        self.failed = {}  # container: when it could not be read

    def follow(self, wanted):
        """From now on these: {container ID: (process ID, {user ID: account})}."""
        self.wanted = wanted

    def read(self, container, pid):
        """What each account used so far: {account: {rx, tx, since}}. None while nobody looks, or can."""
        one, seen = self.containers.get(container), self.seen.get(container)
        if not one or one.pid != pid or not seen or time.monotonic() - seen[0] > 3 * QUIET:
            return None
        totals = dict(one.totals)
        return {name: dict(zip(("rx", "tx"), totals.get(name, (0, 0))), since=one.since) for name in one.accounts.values()}

    def drop(self, container):
        self.containers.pop(container).wire.close()
        self.seen.pop(container, None)

    def begin(self, container, pid, accounts):
        wire = listen(pid)
        try:
            # The number of a process can be given to another one. It must still be that of the container.
            if (gpu_usage.identity(pid, PROC) or (None,))[0] != container:
                raise ProcessLookupError
            self.containers[container] = Container(container, pid, accounts, wire)
        except BaseException:
            wire.close()
            raise

    def round(self):
        wanted = self.wanted
        for container in [c for c, one in self.containers.items() if wanted.get(c, (None,))[0] != one.pid]:
            self.drop(container)
        for container, (pid, accounts) in wanted.items():
            if time.monotonic() - self.failed.get(container, -LATER) < LATER:
                continue
            try:
                counters = self.network(pid)
                if counters is None:
                    raise ProcessLookupError
                one = self.containers.get(container)
                if not one:
                    self.begin(container, pid, accounts)
                else:
                    one.accounts = accounts
                    when, before = self.seen[container]
                    moved = counters["rx"] + counters["tx"] - before
                    if 0 <= moved < LITTLE and time.monotonic() - when < QUIET:
                        continue
                    one.look()
                self.seen[container] = time.monotonic(), counters["rx"] + counters["tx"]
            except (OSError, ValueError, struct.error) as error:
                # The network of a stopped container is let go at once.
                if container in self.containers:
                    self.drop(container)
                if not isinstance(error, (ProcessLookupError, FileNotFoundError)):
                    self.failed[container] = time.monotonic()
                    logging.warning("The connections of container %.12s were not read: %s", container, error)

    def run(self):
        try:
            while True:
                began, worked = time.monotonic(), time.thread_time()
                try:
                    self.round()
                except Exception:
                    logging.exception("Reading the connections failed")
                # However many connections there are, reading them takes a fortieth of one core at most.
                # A look can also wait for a program that holds a connection. Then it is left alone as long.
                time.sleep(max(LOOK, 40 * (time.thread_time() - worked), time.monotonic() - began))
        finally:
            for container in list(self.containers):
                self.drop(container)
