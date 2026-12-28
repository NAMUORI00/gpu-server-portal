"""What each account of a shared container sends and receives, told from answers of the kernel that are made up here."""
import errno
import pathlib
import socket
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import traffic

BOX = "a" * 64
USERS = {1001: "alice", 1002: "bob"}


def connection(number, uid, received, sent, here="10.0.0.2", there="198.51.100.7", inode=0):
    """One TCP connection as the kernel describes it, with a further attribute in front of its counts."""
    family = socket.AF_INET6 if ":" in here else socket.AF_INET
    ends = [socket.inet_pton(family, end).ljust(16, b"\0") for end in (here, there)]
    counts = traffic.COUNTS.pack(sent, received) + bytes(96)
    body = traffic.ANSWER.pack(family, 1, 0, 0, 0, 0, *ends, 0, struct.pack("=Q", number), 0, 0, 0, uid, inode)
    body += struct.pack("=HH", 10, 4) + b"cubic\0" + bytes(2)
    return body + struct.pack("=HH", 4 + len(counts), traffic.INFO) + counts


def message(kind, question=0, body=b""):
    return traffic.HEAD.pack(traffic.HEAD.size + len(body), kind, 0, question, 0) + body


class Wire:
    """Answers with the connections that are open. What waits is heard first."""

    def __init__(self, *connections):
        self.connections, self.waiting, self.patient, self.closed, self.asked = connections, [], True, False, 0

    def setblocking(self, patient):
        self.patient = patient

    def settimeout(self, seconds):
        self.patient = True

    def send(self, data):
        _, kind, flags, question, _ = traffic.HEAD.unpack_from(data)
        family, protocol = data[traffic.HEAD.size : traffic.HEAD.size + 2]
        assert (kind, flags, protocol) == (20, 0x301, socket.IPPROTO_TCP)
        self.asked += 1
        self.waiting += [message(20, question, body) for body in self.connections if body[0] == family]
        self.waiting.append(message(3, question))

    def recv(self, size):
        if not self.waiting:
            raise TimeoutError if self.patient else BlockingIOError
        one = self.waiting.pop(0)
        if isinstance(one, Exception):
            raise one
        return one

    def close(self):
        self.closed = True


class ConnectionTests(unittest.TestCase):
    def start(self, *connections):
        self.wire = Wire(*connections)
        self.one = traffic.Container(BOX, 42, USERS, self.wire)

    def look(self, *connections, closed=()):
        self.wire.connections = connections
        self.wire.waiting += [message(20, 0, body) for body in closed]
        self.one.look()
        return self.one.totals

    def test_an_account_used_what_its_connections_carried(self):
        # What an old connection carried before the first look is from an earlier time.
        self.start(connection(1, 1001, 900, 100))
        self.assertEqual(self.one.totals.get("alice", [0, 0]), [0, 0])
        found = self.look(connection(1, 1001, 1500, 300), connection(2, 1002, 50, 20), connection(3, 0, 70, 70))
        self.assertEqual(found, dict(alice=[600, 200], bob=[50, 20]))
        # Nothing new is counted twice, and a second connection of the same account is added.
        self.look(connection(1, 1001, 1500, 300), connection(2, 1002, 50, 20), connection(4, 1002, 5, 6))
        self.assertEqual(found, dict(alice=[600, 200], bob=[55, 26]))

    def test_the_last_bytes_of_a_closed_connection_count(self):
        self.start()
        self.look(connection(1, 1001, 100, 10))
        # It has lost its user by then. One that was never seen open belongs to nobody.
        found = self.look(closed=[connection(1, 0, 170, 12), connection(9, 0, 5000, 5000)])
        self.assertEqual((found, self.one.open), (dict(alice=[170, 12]), {}))
        # The same, heard of in the middle of an answer.
        self.look(connection(2, 1002, 1, 1))
        self.wire.connections = ()
        with patch.object(self.one, "hear"):
            self.wire.waiting = [message(20, 0, connection(2, 0, 4, 5))]
            self.one.look()
        self.assertEqual(self.one.totals["bob"], [4, 5])

    def test_what_stays_in_the_container_is_left_out(self):
        self.start()
        inside = [("127.0.0.1", "127.0.0.1"), ("10.0.0.2", "10.0.0.2"), ("::1", "::1"), ("::ffff:127.0.0.1", "::ffff:127.0.0.1"), ("2001:db8::2", "2001:db8::2")]
        found = self.look(*[connection(i, 1001, 10, 10, *ends) for i, ends in enumerate(inside)])
        self.assertEqual(found, {})
        outside = [("10.0.0.2", "10.0.0.3"), ("::ffff:10.0.0.2", "::ffff:198.51.100.7"), ("2001:db8::2", "2001:db8::7")]
        found = self.look(*[connection(i, 1001, 10, 10, *ends) for i, ends in enumerate(outside, 10)])
        self.assertEqual(found, dict(alice=[30, 30]))

    def test_several_answers_in_one_message_and_an_error(self):
        both = message(20, 7, connection(1, 1001, 3, 4)) + message(20, 7, connection(2, 1002, 5, 6)) + message(3, 7)
        told = list(traffic.connections(both))
        self.assertEqual([one and one[1:] for _, one in told], [(1001, 0, 3, 4), (1002, 0, 5, 6), None])
        self.assertEqual(list(traffic.connections(both[:20])), [])
        with self.assertRaisesRegex(OSError, "error 2"):
            list(traffic.connections(message(2, 7, struct.pack("=i", -errno.ENOENT))))
        # A listing that ends with an error is not an empty one.
        self.assertEqual(list(traffic.connections(message(3, 7, struct.pack("=i", 0)))), [(7, None)])
        with self.assertRaisesRegex(OSError, "error 2"):
            list(traffic.connections(message(3, 7, struct.pack("=i", -errno.ENOENT))))

    def test_missed_messages_do_not_end_the_counting(self):
        self.start(connection(1, 1001, 0, 0))
        self.wire.waiting = [OSError(errno.ENOBUFS, "full")]
        self.assertEqual(self.look(connection(1, 1001, 8, 9)), dict(alice=[8, 9]))
        # A connection whose end was missed is forgotten in the end, but not by one answer that lacks it.
        self.look()
        self.assertEqual(self.look(connection(1, 1001, 10, 9)), dict(alice=[10, 9]))
        for _ in range(21):
            self.look()
        self.assertEqual(self.one.open, {})
        self.wire.send = lambda data: None
        with self.assertRaises(TimeoutError):
            self.one.look()

    def fake_processes(self, folder, *processes):
        proc, group = folder / "proc", folder / ("cgroup/system.slice/docker-%s.scope" % BOX)
        group.mkdir(parents=True)
        (proc / "42").mkdir(parents=True)
        (proc / "42/cgroup").write_text("0::/system.slice/docker-%s.scope\n" % BOX)
        for pid, uid, name, inode in processes:
            root = proc / str(pid)
            (root / "fd").mkdir(parents=True)
            (root / "comm").write_text(name + "\n")
            (root / "stat").write_text("%d (%s) %s\n" % (pid, name, " ".join(["S"] + ["0"] * 18 + ["7"])))
            (root / "status").write_text("Uid:\t%d\t%d\t%d\t%d\n" % ((uid,) * 4))
            (root / "uid_map").write_text("0 0 4294967295\n")
            (root / "cgroup").write_text("0::/system.slice/docker-%s.scope\n" % BOX)
            (root / "fd/3").symlink_to("socket:[%d]" % inode)
        (group / "cgroup.procs").write_text("".join("%d\n" % p[0] for p in processes))
        return patch.multiple(traffic, PROC=proc, CGROUP=folder / "cgroup")

    def test_a_sign_in_is_found_by_the_process_that_serves_it(self):
        large = traffic.LITTLE
        with tempfile.TemporaryDirectory() as folder:
            # sshd opens the connection as root and hands it to a process of the account. A program of
            # another account with the same file is no sign-in.
            with self.fake_processes(pathlib.Path(folder), (50, 0, "sshd", 777), (51, 1001, "sshd-session", 777), (52, 1002, "python3", 777), (53, 1002, "sshd", 778)):
                self.start()
                self.assertEqual(self.look(connection(1, 0, 10, large, inode=777)), dict(alice=[10, large]))
                # From then on it is known without a search, also when it closes.
                with patch.object(traffic, "processes") as search:
                    self.look(connection(1, 0, 20, 2 * large, inode=777))
                    found = self.look(closed=[connection(1, 0, 25, 3 * large)])
                search.assert_not_called()
                self.assertEqual(found, dict(alice=[25, 3 * large]))

    def test_a_copy_after_a_password_that_was_typed_slowly(self):
        """Meanwhile the connection was searched in vain several times. It is over before the next search would come."""
        now, large = [0], traffic.LITTLE
        for typed in (3, 8, 18, 36):
            for start in (typed, typed + 0.5):
                with self.subTest(typed=start), tempfile.TemporaryDirectory() as folder, self.fake_processes(pathlib.Path(folder), (51, 1001, "sshd", 777)), patch.object(traffic.time, "monotonic", side_effect=lambda: now[0]):
                    find, now[0] = traffic.processes, 0
                    # No process of the account serves it before the password was right.
                    with patch.object(traffic, "processes", side_effect=lambda *one: find(*one) if now[0] >= start else []):
                        self.start()
                        while now[0] < start:
                            now[0] += 0.5
                            self.look(connection(1, 0, 3000, 4000, inode=777))
                        for part in (1, 2, 3):
                            now[0] += 0.5
                            self.look(connection(1, 0, part * 50 * large, 4000, inode=777))
                        self.assertEqual(self.look(closed=[connection(1, 0, 200 * large, 4000)]), dict(alice=[200 * large, 4000]))

    def test_a_connection_that_closes_while_the_others_are_read(self):
        with patch.object(traffic, "processes", return_value=[]) as search:
            self.start()
            self.wire.connections = [connection(1, 0, 9 * traffic.LITTLE, 0)]
            send = self.wire.send

            def ask(data):
                send(data)
                # It is in the answer about the first family. Then the kernel tells that it was closed.
                if data[traffic.HEAD.size] == socket.AF_INET6:
                    self.wire.waiting.insert(0, message(20, 0, connection(1, 0, 9 * traffic.LITTLE, 0)))

            self.wire.send = ask
            self.one.look()
        self.assertEqual((self.one.open, self.one.nobody, search.call_count), ({}, {}, 0))

    def test_a_vain_search_waits_longer_each_time(self):
        now, asked = [0], []
        with patch.object(traffic, "processes", side_effect=lambda *_: asked.append(now[0]) or []), patch.object(traffic.time, "monotonic", side_effect=lambda: now[0]):
            self.start()
            for second in range(1, 401):
                now[0] = second
                self.assertEqual(self.look(connection(1, 0, second * traffic.LITTLE, 0)), {})
        gaps = [b - a for a, b in zip(asked, asked[1:])]
        self.assertEqual((asked[0], gaps, gaps[-1]), (1, sorted(gaps), 60))

    def test_one_that_belongs_to_nobody_keeps_no_other_waiting(self):
        now, asked, large = [0], [], traffic.LITTLE
        with tempfile.TemporaryDirectory() as folder, self.fake_processes(pathlib.Path(folder), (51, 1001, "sshd", 777), (52, 1002, "sshd", 778)):
            find = traffic.processes
            with patch.object(traffic, "processes", side_effect=lambda *one: asked.append(now[0]) or find(*one)), patch.object(traffic.time, "monotonic", side_effect=lambda: now[0]):
                self.start()
                service = connection(1, 0, 3 * large, 0, inode=1)
                for second in range(1, 100):
                    now[0] = second
                    self.look(service)
                before = len(asked)
                self.assertGreater(next(iter(self.one.nobody.values()))[0], 101)
                # A copy over SSH is found in the first look that sees it, and is over a second later.
                now[0] = 100
                self.look(service, connection(2, 0, 50 * large, 9, inode=777))
                now[0] = 101
                self.assertEqual(self.look(service, closed=[connection(2, 0, 90 * large, 9)]), dict(alice=[90 * large, 9]))
                self.assertEqual(len(asked), before + 1)
                # A sign-in that carries little is found when it has lasted for a while, whatever else goes on.
                for now[0] in (102, 103, 104):
                    self.look(service, connection(3, 0, 5000, 700, inode=778))
                self.assertEqual(self.one.totals["bob"], [5000, 700])
                self.assertEqual(asked[before + 1 :], [103])
                # Nobody signs in with a connection of another user.
                before = len(asked)
                for now[0] in range(105, 110):
                    self.look(service, connection(4, 33, now[0] * large, 0, inode=5))
                self.assertEqual(len(asked), before)

    def test_processes_of_a_container_that_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as folder, self.fake_processes(pathlib.Path(folder), (50, 0, "sshd", 1)):
            self.assertEqual(traffic.processes(42, BOX), [50])
            self.assertEqual((traffic.processes(42, "b" * 64), traffic.processes(43, BOX)), ([], []))

    def test_the_thread_goes_home_whatever_happens(self):
        places = []
        library = Mock(setns=lambda handle, kind: places.append(pathlib.Path("/proc/self/fd/%d" % handle).resolve().name) or 0)
        with tempfile.TemporaryDirectory() as folder, patch.object(traffic, "PROC", pathlib.Path(folder)), patch.object(traffic.ctypes, "CDLL", return_value=library):
            (pathlib.Path(folder) / "42/ns").mkdir(parents=True)
            (pathlib.Path(folder) / "42/ns/net").touch()
            with patch.object(traffic.socket, "socket", side_effect=OSError("no socket")), self.assertRaises(OSError):
                traffic.listen(42)
            self.assertEqual((len(places), places[0]), (2, "net"))
            self.assertRegex(places[1], r"^net:\[\d+\]$")
            # A thread that cannot get back ends, so that nothing else is done from there.
            library.setns = Mock(side_effect=[0, -1])
            with patch.object(traffic.socket, "socket"), self.assertLogs(level="CRITICAL"), self.assertRaises(SystemExit):
                traffic.listen(42)
            # One that was not let in stays where it is.
            library.setns = Mock(return_value=-1)
            with self.assertRaises(OSError):
                traffic.listen(42)
            self.assertEqual(library.setns.call_count, 1)


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.now, self.moved, self.wires = 0, {42: 0}, []
        counters = lambda pid: dict(rx=self.moved[pid], tx=0) if pid in self.moved else None
        self.watch = traffic.Watch(counters)
        for change in (
            patch.object(traffic, "listen", side_effect=self.listen),
            patch.object(traffic.gpu_usage, "identity", side_effect=lambda pid, proc: (BOX, 0)),
            patch.object(traffic.time, "monotonic", side_effect=lambda: self.now),
        ):
            change.start()
            self.addCleanup(change.stop)

    def listen(self, pid):
        self.wires.append(Wire(connection(1, 1001, 0, 0)))
        return self.wires[-1]

    def round(self, seconds=0, moved=0):
        self.now += seconds
        self.moved[42] = self.moved.get(42, 0) + moved
        self.watch.round()

    def test_connections_are_read_only_while_something_moves(self):
        self.watch.follow({BOX: (42, USERS)})
        self.assertIsNone(self.watch.read(BOX, 42))
        self.round()
        wire = self.wires[0]
        self.assertEqual(wire.asked, 2)
        self.round(seconds=1, moved=traffic.LITTLE - 1)
        self.assertEqual(wire.asked, 2)
        wire.connections = [connection(1, 1001, 5, 6)]
        self.round(seconds=1, moved=1)
        self.assertEqual(wire.asked, 4)
        self.round(seconds=traffic.QUIET - 1)
        self.assertEqual(wire.asked, 4)
        self.round(seconds=1)
        self.assertEqual(wire.asked, 6)
        used = self.watch.read(BOX, 42)
        self.assertEqual({name: (r["rx"], r["tx"]) for name, r in used.items()}, dict(alice=(5, 6), bob=(0, 0)))
        self.assertEqual(len({r["since"] for r in used.values()}), 1)
        self.assertIsNone(self.watch.read(BOX, 43))
        # Amounts that nobody has added to for long say nothing about now.
        self.now += 4 * traffic.QUIET
        self.assertIsNone(self.watch.read(BOX, 42))
        self.round()
        self.assertIsNotNone(self.watch.read(BOX, 42))

    def test_a_container_that_stops_or_starts_again_is_let_go(self):
        self.watch.follow({BOX: (42, USERS)})
        self.round()
        del self.moved[42]
        with self.assertNoLogs():
            self.watch.round()
        self.assertEqual((self.wires[0].closed, self.watch.containers), (True, {}))
        # Its next process has a network and a count of its own.
        self.moved[43] = 0
        self.watch.follow({BOX: (43, USERS)})
        self.watch.round()
        self.assertEqual((self.watch.containers[BOX].pid, len(self.wires)), (43, 2))
        self.watch.follow({})
        self.watch.round()
        self.assertEqual((self.wires[1].closed, self.watch.containers), (True, {}))

    def test_a_process_number_that_was_given_to_another_is_not_followed(self):
        self.watch.follow({"b" * 64: (42, USERS)})
        with self.assertNoLogs():
            self.watch.round()
        self.assertEqual((self.wires[0].closed, self.watch.containers), (True, {}))

    def test_what_cannot_be_read_is_told_once_and_tried_again_later(self):
        self.watch.follow({BOX: (42, USERS)})
        self.round()
        self.wires[0].send = Mock(side_effect=OSError("gone"))
        with self.assertLogs(level="WARNING") as told:
            self.round(seconds=1, moved=traffic.LITTLE)
        self.assertEqual((len(told.output), self.wires[0].closed, self.watch.read(BOX, 42)), (1, True, None))
        self.round(seconds=traffic.LATER - 1)
        self.assertEqual(len(self.wires), 1)
        self.round(seconds=1)
        self.assertEqual(len(self.wires), 2)

    def test_reading_never_takes_more_than_a_small_part_of_the_time(self):
        slept = []

        def sleep(seconds):
            slept.append(seconds)
            if len(slept) == 4:
                raise SystemExit

        self.watch.follow({BOX: (42, USERS)})
        # Seconds of work, and seconds until it was done. In the third look a program held its connection.
        costs, worked, look = iter([(0.001, 0.001), (0.3, 0.4), (0.002, 7), (0, 0)]), [0], self.watch.round

        def slow():
            look()
            work, passed = next(costs)
            worked[0] += work
            self.now += passed
            if len(slept) == 3:
                raise RuntimeError("unexpected")

        with (
            patch.object(self.watch, "round", slow),
            patch.object(traffic.time, "thread_time", side_effect=lambda: worked[0]),
            patch.object(traffic.time, "sleep", sleep),
            self.assertLogs(level="ERROR"),
            self.assertRaises(SystemExit),
        ):
            self.watch.run()
        self.assertEqual([round(s, 3) for s in slept], [traffic.LOOK, 12, 7, traffic.LOOK])
        # A thread that ends takes nothing of a container with it.
        self.assertTrue(self.wires[0].closed)


if __name__ == "__main__":
    unittest.main()
