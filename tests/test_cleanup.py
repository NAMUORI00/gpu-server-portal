"""What may be removed from Docker's disk, what stays, and that nothing else goes."""

import copy
import errno
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, unquote

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import activity_view, broker, cleanup, docker_console, hotops, lifecycle, session_worker, telemetry

GB = 10**9
TASK, OTHER = "a1b2c3d4e5f6", "0123456789ab"
STOPPED = "2026-11-21T01:00:00Z"
hexid = lambda text: __import__("hashlib").sha256(text.encode()).hexdigest()
image_id = lambda text: "sha256:" + hexid(text)


class Docker:
    """A Docker with made-up contents that keeps the rules of the real one about what it refuses."""

    def __init__(self):
        self.containers, self.images, self.networks, self.volumes, self.cache = {}, {}, {}, [], []
        self.asked, self.before = [], None
        for name in ("bridge", "host", "none"):
            self.network(name, driver={"none": "null"}.get(name, name))

    def container(self, name, image="base", state="exited", networks=("bridge",), size=0, labels=None, volumes=(), tag=None, mounts=()):
        self.containers[hexid(name)] = dict(
            Id=hexid(name),
            Name="/" + name,
            Image=image_id(image),
            Created="2026-11-20T01:02:03.123456789Z",
            LogPath="",
            Config=dict(Image=tag or image, Labels=labels),
            State=dict(Status=state, Running=state == "running", FinishedAt="0001-01-01T00:00:00Z" if state == "created" else STOPPED),
            HostConfig=dict(NetworkMode=networks[0]),
            NetworkSettings=dict(Networks={n: dict(NetworkID=hexid("net " + n)) for n in networks}),
            Mounts=[dict(Type="volume", Name=v) for v in volumes] + [dict(Type="bind", Source=place) for place in mounts],
            size=size,
        )

    def image(self, name, tags=(), size=GB, shared=0, parent="", digests=(), step=False):
        """`step`: a nameless image between two others, as the old builder leaves them. Docker lists it only among all."""
        self.images[image_id(name)] = dict(Id=image_id(name), RepoTags=list(tags), RepoDigests=list(digests), Size=size, SharedSize=shared, Created=1_790_000_000, ParentId=image_id(parent) if parent else "", step=step)

    def network(self, name, driver="bridge", bridge=None):
        self.networks[hexid("net " + name)] = dict(Id=hexid("net " + name), Name=name, Driver=driver, Options={"com.docker.network.bridge.name": bridge} if bridge else {})

    def run(self, *command, timeout=None):
        if command[1] == "ps":
            return "\n".join(self.containers)
        kind, wanted = (self.images, command[3:]) if command[1] == "image" else (self.containers, command[2:])
        found = [kind[number] for number in wanted if number in kind]
        if len(found) < len(wanted):
            raise subprocess.CalledProcessError(1, command, json.dumps(found), "Error: No such object: " + wanted[-1])
        return json.dumps(found)

    def ask(self, method, path, timeout=20):
        path, _, how = path.partition("?")
        self.asked.append((method, path, how))
        if path in ("/version", "/info"):
            return 200, dict(ApiVersion="1.46", DockerRootDir="/")
        assert path.startswith("/v1.44/"), path
        what, _, name = path[len("/v1.44/") :].partition("/")
        name = unquote(name)
        if method == "GET" and what == "containers":
            assert how == "size=1", how
            one = self.containers.get(name.partition("/")[0])
            return (200, dict(Id=one["Id"], SizeRw=one["size"])) if one else (404, dict(message="No such container"))
        if method == "GET":
            return 200, {
                "system": dict(
                    Images=[{k: v for k, v in i.items() if k not in ("ParentId", "step")} for i in self.images.values() if not i["step"]],
                    LayersSize=sum(i["Size"] - i["SharedSize"] for i in self.images.values()),
                    BuildCache=self.cache,
                    Containers=[dict(Id=c["Id"], SizeRw=c["size"]) for c in self.containers.values()],
                    # A volume with options of its own lies elsewhere, and Docker does not measure it.
                    Volumes=[v for v in self.volumes if not v.get("Options")],
                ),
                "networks": list(self.networks.values()),
                "volumes": dict(Volumes=self.volumes),
                "images": [dict(Id=i["Id"], ParentId=i["ParentId"]) for i in self.images.values() if how == "all=1" or not i["step"]],
            }[what]
        if self.before:
            self.before(what, name)
        if what == "build":
            freed, self.cache = sum(c["Size"] for c in self.cache), []
            return 200, dict(SpaceReclaimed=freed)
        if what == "containers":
            if name not in self.containers:
                return 404, dict(message="No such container")
            if self.containers[name]["State"]["Running"]:
                return 409, dict(message="container is running")
            del self.containers[name]
        if what == "networks":
            if any(end["NetworkID"] == name for c in self.containers.values() if c["State"]["Running"] for end in c["NetworkSettings"]["Networks"].values()):
                return 403, dict(message="network has active endpoints")
            self.networks.pop(name)
        if what == "images" and method == "POST":
            self.images[name.partition("/")[0]]["RepoTags"].append("%(repo)s:%(tag)s" % dict(parse_qsl(how)))
            return 201, {}
        if what == "images":
            image = next((i for i in self.images.values() if name in (i["Id"], *i["RepoTags"], *i["RepoDigests"])), None)
            if not image:
                return 404, dict(message="No such image")
            if name == image["Id"] and len(image["RepoTags"]) > 1:
                return 409, dict(message="image is referenced in multiple repositories")
            if len(image["RepoTags"]) > 1:
                image["RepoTags"].remove(name)
                return 200, []
            if any(c["Image"] == image["Id"] for c in self.containers.values()):
                return 409, dict(message="image is being used")
            if any(i["ParentId"] == image["Id"] for i in self.images.values()):
                # By its last name it only loses that name, and Docker calls this a success.
                if name in image["RepoTags"]:
                    image["RepoTags"].remove(name)
                    return 200, []
                return 409, dict(message="image has dependent child images")
            del self.images[image["Id"]]
        return 200, {}


class CleanupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = pathlib.Path(folder.name)
        self.plans = self.state / "plans"
        for name in ("jobs", "maintenance", "recovery", "changes", "plans"):
            (self.state / name).mkdir()
        self.docker = Docker()
        self.config = dict(
            write_gpus=[0],
            write_labs=["vision", "robot"],
            labs=dict(
                vision=dict(title="영상처리 연구실", gpu=0, prefix="", users=[dict(name="haneul", container="vision-h200"), dict(name="bada", container="vision-h200")]),
                robot=dict(title="로봇제어 연구실", gpu=0, prefix="lh-robot-", users=[dict(name="namu")]),
            )
        )
        self.docker.image("base", ["lab-base:1"], size=20 * GB)
        self.docker.container("vision-h200", state="running", networks=("lh-net-12001",))
        self.docker.container("lh-robot-namu", state="exited", networks=("lh-net-12002",))
        for number in (12001, 12002):
            self.docker.network("lh-net-%d" % number, bridge="lh%d" % number)
        for target, name, value in (
            (hotops, "STATE", self.state),
            (hotops, "cfg", lambda: copy.deepcopy(self.config)),
            (hotops, "run", self.docker.run),
            (hotops, "management_busy", lambda: False),
            (lifecycle, "PLANS", self.plans),
            (cleanup, "ask", self.docker.ask),
            (cleanup, "MEASURED", [None]),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, place, **content):
        (self.state / (place + ".json")).write_text(json.dumps(content))

    def rows(self):
        """The lines by each of the names that stand in them."""
        return {name: row for row in cleanup.listing(cleanup.look()) for name in row["names"] or [row["kind"]]}

    def why(self, name):
        return self.rows()[name]["why"]

    def measured(self, stopped=STOPPED, **sizes):
        """Writes down what containers held when they were stopped at that time."""
        hotops.save(cleanup.sizes_file(), dict(time=1, containers={hexid(name): [size, stopped] for name, size in sizes.items()}, volumes={}))

    def tidy(self, *names, **changed):
        """Removes these lines in the way of the page and returns the job as it was written down."""
        rows = self.rows()
        with patch.object(cleanup.threading, "Thread") as thread:
            cleanup.submit(dict(picks=".".join(rows[name]["key"] for name in names), ack_delete="yes", **changed))
        self.assertTrue(hotops.JOB_LOCK.locked())
        thread.call_args.kwargs["target"](*thread.call_args.kwargs["args"])
        self.assertFalse(hotops.JOB_LOCK.locked())
        (path,) = [p for p in (self.state / "jobs").glob("*.json") if json.loads(p.read_text()).get("kind") == "cleanup"]
        return json.loads(path.read_text())

    # ------------------------------------------------------------ containers
    def test_containers_of_labs_and_running_ones_stay(self):
        # A container for each account, one of them switched off.
        self.config["labs"]["speech"] = dict(title="음성 연구실", gpu=0, prefix="", users=[dict(name=name, container="speech-h200-" + name) for name in ("bom", "yeoreum")])
        self.docker.container("speech-h200-bom", state="running")
        self.docker.container("speech-h200-yeoreum", state="exited")
        self.docker.container("model-server", state="running")
        self.docker.container("resting", state="paused")
        self.docker.container("trial", size=80 * GB)
        self.docker.container("never-started", state="created")
        rows = self.rows()
        self.assertEqual({n: rows[n]["why"] for n in ("vision-h200", "lh-robot-namu", "speech-h200-bom", "speech-h200-yeoreum", "model-server", "resting", "trial", "never-started")},
                         {"vision-h200": "lab", "lh-robot-namu": "lab", "speech-h200-bom": "lab", "speech-h200-yeoreum": "lab", "model-server": "running", "resting": "running", "trial": "", "never-started": ""})
        self.assertEqual((rows["lh-robot-namu"]["title"], rows["trial"]["lab"]), ("로봇제어 연구실", None))
        self.assertGreater(rows["trial"]["at"], rows["never-started"]["at"])  # Switched off later than the other was made.

    def test_what_a_merge_put_aside_is_one_line_once_the_merge_ended_well(self):
        names = ["old-%s-merge-%s" % (user, TASK) for user in ("haneul", "bada")]
        for name in names:
            self.docker.container(name)
        for state, retained, expected in (("complete", names, ""), ("complete", names[:1], "unsure"), ("failed", names, "unsure"), ("interrupted", names, "unsure"), ("running", names, "unsure")):
            with self.subTest(state=state, retained=len(retained)):
                self.write("jobs/" + TASK, id=TASK, lab="vision", kind="layout", state=state, retained=retained)
                rows = [row for row in cleanup.listing(cleanup.look()) if set(row["names"]) & set(names)]
                if expected:
                    self.assertIn(expected, [row["why"] for row in rows])
                    self.assertFalse([row for row in rows if not row["why"] and len(row["ids"]) > 1])
                    self.assertEqual(sum(len(row["ids"]) for row in rows), 2)  # What may go and what may not are never one line.
                else:
                    self.assertEqual([(row["names"], row["why"], row["way"], row["title"]) for row in rows], [(sorted(names), "", "merge", "영상처리 연구실")])
        (self.state / "jobs" / (TASK + ".json")).unlink()
        self.assertEqual({self.why(name) for name in names}, {"unsure"})  # Nothing is known about it.
        (self.state / "jobs" / (TASK + ".json")).write_text("{ damaged")
        self.assertEqual({self.why(name) for name in names}, {"unsure"})

    def test_the_way_back_stays_while_the_lab_does_not_run(self):
        name = "vision-h200-rollback-" + TASK
        self.docker.container(name)
        self.write("maintenance/" + TASK, id=TASK, lab="vision", user="haneul", state="complete", original=dict(Id=hexid(name)))
        self.assertEqual(self.why(name), "")
        self.docker.container("vision-h200", state="exited", networks=("lh-net-12001",))
        self.assertEqual(self.why(name), "lab_off")
        del self.docker.containers[hexid("vision-h200")]
        self.assertEqual(self.why(name), "lab_off")
        # The lab itself is gone from the settings: nothing is left to go back to.
        del self.config["labs"]["vision"]
        self.assertEqual(self.why(name), "")

    def test_what_a_change_or_a_split_put_aside(self):
        name = "vision-h200-rollback-" + TASK
        self.docker.container(name)
        for place, note, way, why in (
            ("maintenance", dict(state="complete", changes=[dict(original=hexid(name))]), "change", ""),
            ("maintenance", dict(state="complete", changes=[dict(original=hexid("another"))]), "change", "unsure"),
            ("maintenance", dict(state="recovery_required", changes=[dict(original=hexid(name))]), "change", "unsure"),
            ("maintenance", dict(state="snapshot_saved", original=dict(Id=hexid(name))), "change", "unsure"),
            ("jobs", dict(state="complete", kind="layout", retained=name), "split", ""),
            ("jobs", dict(state="failed", kind="layout", retained=name), "split", "unsure"),
        ):
            with self.subTest(place=place, state=note["state"]):
                self.write(place + "/" + TASK, id=TASK, lab="vision", **note)
                row = self.rows()[name]
                self.assertEqual((row["way"], row["why"]), (way, why))
                (self.state / place / (TASK + ".json")).unlink()

    def test_what_a_failed_creation_left_may_go_but_not_while_a_task_of_the_lab_is_open(self):
        self.docker.container("lh-vision-ondal", labels={"labharbor.lab": "vision"})
        self.assertEqual((self.why("lh-vision-ondal"), self.rows()["lh-vision-ondal"]["title"]), ("", "영상처리 연구실"))
        # A backup is written down without a kind, and so is a change of GPUs in the other folder.
        for place, kind, state, why in (
            ("jobs", dict(kind="account"), "failed", ""),
            ("jobs", dict(kind="account"), "interrupted", "unsure"),
            ("jobs", dict(kind="layout"), "running", "unsure"),
            ("jobs", {}, "interrupted", ""),
            ("maintenance", {}, "running", "unsure"),
        ):
            self.write(place + "/" + TASK, id=TASK, lab="vision", state=state, **kind)
            self.assertEqual(self.why("lh-vision-ondal"), why, (place, kind, state))
            (self.state / place / (TASK + ".json")).unlink()

    def test_a_container_of_a_lab_that_somebody_renamed_stays(self):
        self.config["labs"]["speech"] = dict(title="음성 연구실", gpu=0, prefix="", storage="/srv/labs/speech", users=[dict(name="bom", container="speech-h200")])
        self.config["write_labs"].append("speech")
        self.docker.container("speech-old", mounts=["/srv/labs/speech/bom"])
        self.docker.container("robot-old", labels={"labharbor.lab": "robot"})
        self.docker.container("trial", mounts=["/srv/labs/speech-2/files", "/srv/labs"])
        # Neither lab has a container under the name that is known: it may be one of those that are off.
        del self.docker.containers[hexid("lh-robot-namu")]
        rows = self.rows()
        self.assertEqual({name: (rows[name]["why"], rows[name].get("title")) for name in ("speech-old", "robot-old", "trial")},
                         {"speech-old": ("lost", "음성 연구실"), "robot-old": ("lost", "로봇제어 연구실"), "trial": ("", None)})
        # With the lab's own container there, the other one is what some earlier work left.
        self.docker.container("speech-h200")
        self.docker.container("lh-robot-namu")
        self.assertEqual([self.why(name) for name in ("speech-old", "robot-old")], ["", ""])

    def test_nothing_of_a_lab_that_is_kept_from_changes_is_offered(self):
        name = "vision-h200-merge-" + TASK
        self.docker.container(name)
        self.docker.image("copy", ["labharbor-snapshot:" + OTHER])
        self.write("jobs/" + TASK, id=TASK, lab="vision", kind="layout", state="complete", retained=[name])
        self.write("maintenance/" + OTHER, id=OTHER, lab="vision", state="complete")
        copy = "labharbor-snapshot:" + OTHER
        self.assertEqual([(self.rows()[one]["why"], self.rows()[one]["title"]) for one in (name, copy)], [("", "영상처리 연구실")] * 2)
        self.config["write_labs"] = ["robot"]
        self.assertEqual([self.why(one) for one in (name, copy)], ["protected"] * 2)
        # A lab whose GPU may not be changed is kept from changes, too.
        self.config["write_labs"], self.config["labs"]["vision"]["gpu"] = ["robot", "vision"], 3
        self.assertEqual([self.why(one) for one in (name, copy)], ["protected"] * 2)
        # So is one with several GPUs of which one may not be changed.
        self.config["labs"]["vision"].update(gpu=0, gpus=[0, 3])
        self.assertEqual([self.why(one) for one in (name, copy)], ["protected"] * 2)
        self.config["labs"]["vision"]["gpus"] = [0]
        self.assertEqual([self.why(one) for one in (name, copy)], ["", ""])

    def test_what_a_waiting_lab_or_a_restart_needs_stays(self):
        self.docker.image("cuda", ["nvidia/cuda:12.8.0-base"])
        self.docker.image("lost", ["lab-old:1"])
        self.docker.container("lh-new-sol", image="lost")
        self.docker.container("moved")
        for name in ("lh-net-12009", "net-of-old"):
            self.docker.network(name, bridge="br-" + name[-4:])
        self.assertEqual({self.why(n) for n in ("nvidia/cuda:12.8.0-base", "lh-new-sol", "moved")}, {""})
        self.assertEqual(self.rows()["lh-net-12009"]["names"], ["lh-net-12009", "net-of-old"])
        self.write("plans/new", id="new", user="sol", uid=12009, official_image="nvidia/cuda:12.8.0-base")
        self.write("recovery/vision", containers=[dict(name="moved", image=image_id("lost"), bridges=["br--old"])])
        rows = self.rows()
        self.assertEqual([rows[n]["why"] for n in ("nvidia/cuda:12.8.0-base", "lh-new-sol", "moved")], ["plan", "plan", "recovery"])
        self.assertFalse([row for row in rows.values() if row["kind"] == "network"])
        del self.docker.containers[hexid("lh-new-sol")]
        self.assertEqual(self.why("lab-old:1"), "recovery")

    def test_without_the_records_nothing_is_offered(self):
        for place in ("plans/new", "recovery/vision", "changes/vision-recovery"):
            (self.state / (place + ".json")).write_text("{ damaged")
            with self.assertRaisesRegex(ValueError, "관리 기록"):
                cleanup.listing(cleanup.look())
            # The page of a container opens all the same.
            self.assertEqual(cleanup.line_of(hexid("vision-h200"))["why"], "unread")
            (self.state / (place + ".json")).unlink()

    # ------------------------------------------------------------ images, networks, volumes, cache
    def test_images(self):
        docker = self.docker
        docker.image("copy", ["labharbor-snapshot:" + TASK], parent="base", shared=GB)
        docker.image("two", ["labharbor-snapshot:%s-2" % OTHER])
        docker.image("tool", ["tool:2", "labharbor-base:" + "f" * 64], size=30 * GB, shared=8 * GB)
        docker.image("older", digests=["tool@sha256:" + "e" * 64])
        docker.image("nameless", ["labharbor-base:" + "d" * 64])
        docker.image("by-number")
        docker.container("trial", image="by-number")
        self.write("maintenance/" + TASK, id=TASK, lab="vision", state="complete")
        rows = {row["ids"][0]: row for row in cleanup.listing(cleanup.look()) if row["kind"] == "image"}
        found = {name: rows[image_id(name)] for name in ("base", "copy", "two", "tool", "older", "nameless", "by-number")}
        self.assertEqual({name: row["why"] for name, row in found.items()},
                         {"base": "used", "copy": "", "two": "unsure", "tool": "", "older": "", "nameless": "", "by-number": "used"})
        self.assertEqual((found["base"]["by"], found["base"]["off"]), (["vision-h200", "lh-robot-namu"], False))  # Those that run come first.
        self.assertEqual((found["by-number"]["by"], found["by-number"]["off"]), (["trial"], True))
        self.assertEqual([(found[n]["names"], found[n]["named"]) for n in ("tool", "older", "nameless")], [(["tool:2"], True), (["tool"], False), ([], False)])
        self.assertEqual((found["tool"]["bytes"], found["tool"]["whole"]), (22 * GB, 30 * GB))
        # The image a copy was made from cannot go before the copy, although no container uses it.
        docker.containers.clear()
        self.assertEqual(self.why("lab-base:1"), "base")

    def test_an_image_below_the_steps_of_another_stays(self):
        self.docker.image("ground", ["ground:1"])
        self.docker.image("step", parent="ground", step=True)
        self.docker.image("built", ["built:1"], parent="step")
        self.assertEqual((self.why("ground:1"), self.why("built:1")), ("base", ""))
        self.assertNotIn(image_id("step"), [row["ids"][0] for row in cleanup.listing(cleanup.look())])

    def test_the_name_a_lab_was_made_with_stays(self):
        # The name moved on to a newer image. The console asks Docker for it when a lab is added.
        self.docker.image("newer", ["lab-tools:latest"])
        self.assertEqual(self.why("lab-tools:latest"), "")
        self.docker.container("trial", tag="lab-tools")
        self.assertEqual(self.why("lab-tools:latest"), "")
        self.docker.container("vision-h200", state="running", tag="docker.io/library/lab-tools")
        self.assertEqual((self.why("lab-tools:latest"), self.rows()["lab-tools:latest"]["by"]), ("used", ["vision-h200"]))
        for text, name in (("a", "a:latest"), ("a:1", "a:1"), ("host:5000/a", "host:5000/a:latest"), ("docker.io/library/a:1", "a:1"), ("docker.io/b/a", "b/a:latest"), ("a@sha256:0", "a@sha256:0"), ("sha256:0", "sha256:0")):
            self.assertEqual(cleanup.full_name(text), name)

    def test_a_lab_made_from_an_image_by_its_number_counts_once(self):
        lab = self.docker.containers[hexid("vision-h200")]
        lab["Config"]["Image"] = lab["Image"]
        self.assertEqual(self.rows()["lab-base:1"]["by"], ["vision-h200", "lh-robot-namu"])

    def test_a_network_of_a_container_that_is_off_is_in_use(self):
        for name in ("ov-1", "ov-2"):
            self.docker.network(name)
        self.docker.network("plain", driver="macvlan")
        (row,) = [row for row in cleanup.listing(cleanup.look()) if row["kind"] == "network"]
        self.assertEqual((row["names"], row["why"], row["bytes"]), (["ov-1", "ov-2"], "", 0))

    def test_a_console_that_only_watches_offers_nothing(self):
        self.docker.container("trial")
        self.docker.network("ov-1")
        key = self.rows()["trial"]["key"]
        self.config["write_gpus"] = []
        self.assertEqual({row["why"] for row in self.rows().values()} & {"", "policy"}, {"policy"})
        with self.assertRaisesRegex(ValueError, "목록이 바뀌었습니다"):
            cleanup.submit(dict(picks=key, ack_delete="yes"))
        self.assertFalse(hotops.JOB_LOCK.locked())

    def test_volumes_are_shown_and_never_offered(self):
        self.docker.volumes = [dict(Name="models", CreatedAt="2026-12-08T10:00:00+09:00", UsageData=dict(Size=17 * GB)), dict(Name="alone", UsageData=dict(Size=-1))]
        # At two places in the container: named once all the same.
        self.docker.container("trial", volumes=["models", "models"])
        rows = self.rows()
        self.assertEqual([(rows[n]["why"], rows[n]["by"]) for n in ("models", "alone")], [("data", ["trial"]), ("data", [])])
        self.docker.containers.clear()
        self.assertEqual({self.why("models"), self.why("alone")}, {"data"})

    def test_the_build_cache_counts_only_what_no_image_has(self):
        part = lambda size, **more: dict(dict(Size=size, Shared=False, InUse=False, CreatedAt="2026-12-01T00:00:00Z"), **more)
        self.docker.cache = [part(GB, LastUsedAt="2026-12-20T00:00:00Z"), part(5 * GB, Shared=True), part(2 * GB, InUse=True)]
        self.assertEqual((self.rows()["cache"]["bytes"], self.rows()["cache"]["at"]), (GB, cleanup.moment("2026-12-20T00:00:00Z")))
        self.assertEqual(next(p for p in cleanup.view()["parts"] if p["kind"] == "cache"), dict(kind="cache", bytes=3 * GB, free=GB))
        self.docker.cache = self.docker.cache[1:]
        self.assertNotIn("cache", self.rows())

    # ------------------------------------------------------------ the page
    def test_sizes_are_measured_in_the_background_and_kept(self):
        self.docker.container("trial", size=80 * GB)
        with patch.object(cleanup.threading, "Thread") as thread, patch.object(cleanup, "TRIED", [0]):
            first = cleanup.view()
            thread.call_args.kwargs["target"]()
            again = cleanup.view()
            self.assertEqual(thread.call_count, 1)
            # A new container is asked for alone: for all of them Docker would walk through every file again.
            self.docker.container("newer", size=GB)
            self.docker.asked.clear()
            self.assertTrue(cleanup.view()["measuring"])
            thread.call_args.kwargs["target"]()
            self.assertEqual([one[1] for one in self.docker.asked if one[2] in ("size=1", "type=container&type=volume")], ["/v1.44/containers/%s/json" % hexid("newer")])
            newer = cleanup.view()
            self.assertEqual((newer["measuring"], newer["measured"]), (False, again["measured"]))
            # So is one that ran when it was measured and is off now: it may have written more until then.
            self.docker.containers[hexid("vision-h200")].update(State=dict(Status="exited", Running=False, FinishedAt=STOPPED), size=9 * GB)
            self.docker.asked.clear()
            now = cleanup.view()
            self.assertEqual((now["measuring"], next(row for row in now["rows"] if row["names"] == ["vision-h200"])["bytes"]), (True, None))
            thread.call_args.kwargs["target"]()
            self.assertEqual([one[1] for one in self.docker.asked if one[2] == "size=1"], ["/v1.44/containers/%s/json" % hexid("vision-h200")])
            now = cleanup.view()
            self.assertEqual((now["measuring"], next(row for row in now["rows"] if row["names"] == ["vision-h200"])["bytes"]), (False, 9 * GB))
        size = lambda found, name="trial": next(row for row in found["rows"] if row["names"] == [name])["bytes"]
        self.assertEqual((size(newer, "newer"), size(newer)), (GB, 80 * GB))
        self.assertEqual((first["measuring"], size(first), first["measured"]), (True, None, None))
        self.assertEqual((again["measuring"], size(again)), (False, 80 * GB))
        self.assertEqual(again["counts"], dict(free=1, stay=3))
        self.assertEqual(next(p for p in again["parts"] if p["kind"] == "container"), dict(kind="container", bytes=80 * GB, free=80 * GB))
        self.assertEqual(again["disk"]["system"], True)

    def test_what_docker_does_not_measure_is_not_asked_for_again(self):
        self.docker.volumes = [dict(Name="models", UsageData=dict(Size=GB)), dict(Name="elsewhere", Options=dict(type="nfs")), dict(Name="other", UsageData=dict(Size=-1))]
        with patch.object(cleanup.threading, "Thread") as thread, patch.object(cleanup, "TRIED", [0]):
            cleanup.view()
            thread.call_args.kwargs["target"]()
            found = cleanup.view()
            self.assertEqual((found["measuring"], thread.call_count), (False, 1))
        self.assertEqual({row["names"][0]: row["bytes"] for row in found["rows"] if row["kind"] == "volume"}, dict(models=GB, elsewhere=None, other=None))
        self.assertEqual(next(p for p in found["parts"] if p["kind"] == "volume")["bytes"], GB)

    def test_a_failed_measurement_is_not_tried_again_at_once(self):
        with patch.object(cleanup.threading, "Thread") as thread, patch.object(cleanup, "TRIED", [0]), patch.object(cleanup, "read", wraps=cleanup.read) as read:
            cleanup.view()
            read.side_effect = ValueError("Docker is away")
            with self.assertLogs(level="ERROR"):
                thread.call_args.kwargs["target"]()
            read.side_effect = None
            self.assertFalse(cleanup.view()["measuring"])
            self.assertEqual(thread.call_count, 1)
            cleanup.TRIED[0] -= cleanup.PAUSE
            self.assertTrue(cleanup.view()["measuring"])
            cleanup.MEASURING.release()

    def test_a_busy_docker_does_not_hold_up_the_start_page(self):
        waits = []

        def ask(method, path, timeout=20):
            waits.append(timeout)
            if late:
                raise TimeoutError("timed out")
            return self.docker.ask(method, path, timeout)

        with patch.object(cleanup, "ask", ask), patch.object(cleanup, "ROOT", [None, 0]):
            late = True
            self.assertIsNone(telemetry.docker_disk())
            late = False
            self.assertEqual(telemetry.docker_disk()["path"], "/")
            late = True
            # The folder is known now. How full its disk is does not take Docker at all.
            self.assertEqual(telemetry.docker_disk()["path"], "/")
            self.assertEqual(waits, [2, 2])
            # From time to time it is asked for again. Without an answer what is known holds as long as before.
            cleanup.ROOT[1] -= cleanup.TTL
            self.assertEqual([telemetry.docker_disk()["path"] for _ in range(2)], ["/", "/"])
            self.assertEqual(waits, [2, 2, 2])

    def test_what_a_container_printed_counts_as_its_own(self):
        folder = self.state / "box"
        folder.mkdir()
        for name, length in (("x-json.log", 1000), ("x-json.log.1", 500), ("config.v2.json", 70)):
            (folder / name).write_bytes(b"x" * length)
        known, runs = dict(containers={"x": [10, ""]}), dict(Status="running")
        self.assertEqual(cleanup.size_of(dict(Id="x", State=runs, LogPath=str(folder / "x-json.log")), known), 1510)
        self.assertEqual(cleanup.size_of(dict(Id="x", State=runs, LogPath=""), known), 10)
        self.assertIsNone(cleanup.size_of(dict(Id="y", State=runs, LogPath=""), known))

    def test_a_running_clean_up_is_told_without_asking_docker(self):
        self.write("jobs/" + TASK, id=TASK, kind="cleanup", state="running", total=5, done=2, removed=[], left=[])
        self.assertNotIn("job", cleanup.view())  # Nobody works on it: it was cut off.
        self.docker.asked.clear()
        with patch.object(hotops, "management_busy", lambda: True):
            self.assertEqual(cleanup.view()["job"]["total"], 5)
        self.assertEqual(self.docker.asked, [])

    def test_the_page_of_one_container(self):
        self.docker.container("trial")
        line = cleanup.line_of(hexid("trial"))
        self.assertEqual((line["key"], line["why"]), (self.rows()["trial"]["key"], ""))
        self.assertIsNone(cleanup.line_of("0" * 64))

    def test_the_page_of_one_container_says_how_much_it_holds_now(self):
        self.docker.container("trial", size=3 * GB)
        asked = lambda: [one[1] for one in self.docker.asked if one[2] == "size=1"]
        self.assertEqual((cleanup.line_of(hexid("trial"))["bytes"], len(asked())), (3 * GB, 1))
        # It stays as it is until somebody starts it. Then it is measured anew.
        self.assertEqual((cleanup.line_of(hexid("trial"))["bytes"], len(asked())), (3 * GB, 1))
        self.docker.containers[hexid("trial")].update(State=dict(Status="exited", Running=False, FinishedAt="2026-11-22T01:00:00Z"), size=70 * GB)
        self.assertEqual((cleanup.line_of(hexid("trial"))["bytes"], len(asked())), (70 * GB, 2))
        # The page waits a moment for a large one and then opens without the size, and so it does beside another measurement.
        self.docker.container("large", size=GB)
        with patch.object(cleanup.threading, "Thread") as thread:
            self.assertIsNone(cleanup.line_of(hexid("large"))["bytes"])
            thread.return_value.join.assert_called_once_with(3)
            self.assertIsNone(cleanup.line_of(hexid("large"))["bytes"])
            self.assertEqual(thread.call_count, 1)
            thread.call_args.kwargs["target"]()
        self.assertEqual(cleanup.line_of(hexid("large"))["bytes"], GB)
        # What Docker does not tell is not asked for each time.
        self.docker.container("silent")
        with patch.object(cleanup, "ask", side_effect=lambda *a: (500, dict(message="busy")) if a[1].endswith("size=1") else self.docker.ask(*a)) as ask:
            self.assertEqual([cleanup.line_of(hexid("silent"))["bytes"] for _ in range(2)], [None, None])
            self.assertEqual(len([one for one in ask.call_args_list if "size=1" in one.args[1]]), 1)

    # ------------------------------------------------------------ removing
    def test_nothing_goes_without_a_choice_an_agreement_and_an_unchanged_list(self):
        self.docker.container("trial")
        key = self.rows()["trial"]["key"]
        taken = self.rows()["vision-h200"]["key"]
        for request, words in (
            (dict(ack_delete="yes"), "선택"),
            (dict(picks="", ack_delete="yes"), "선택"),
            (dict(picks=key), "확인"),
            (dict(picks=key + ".ffffffff", ack_delete="yes"), "바뀌었습니다"),
            (dict(picks=taken, ack_delete="yes"), "바뀌었습니다"),
        ):
            with self.assertRaisesRegex(ValueError, words):
                cleanup.submit(request)
            self.assertFalse(hotops.JOB_LOCK.locked())
        with hotops.JOB_LOCK, self.assertRaisesRegex(ValueError, "진행 중"):
            cleanup.submit(dict(picks=key, ack_delete="yes"))
        self.assertFalse([one for one in self.docker.asked if one[0] != "GET"])

    def test_removes_what_was_chosen_and_nothing_else(self):
        docker = self.docker
        docker.container("trial", size=80 * GB)
        docker.container("other", size=GB)
        docker.image("tool", ["tool:1", "tool:latest"], size=30 * GB, shared=8 * GB)
        docker.image("kept", ["kept:1"])
        docker.network("ov-1")
        docker.cache = [dict(Size=GB, Shared=False, InUse=False), dict(Size=7 * GB, Shared=True, InUse=False)]  # The larger part is in an image, too.
        docker.volumes = [dict(Name="models", UsageData=dict(Size=GB))]
        self.measured(trial=80 * GB)
        job = self.tidy("cache", "ov-1", "tool:1", "trial")
        self.assertEqual((job["state"], job["message"], job["freed"], job["total"]), ("complete", "정리 완료", 103 * GB, 4))
        self.assertEqual([(one["kind"], one["names"]) for one in job["removed"]],
                         [("container", ["trial"]), ("image", ["tool:1", "tool:latest"]), ("network", ["ov-1"]), ("cache", [])])
        self.assertEqual(job["left"], [])
        self.assertEqual({c["Name"] for c in docker.containers.values()}, {"/vision-h200", "/lh-robot-namu", "/other"})
        self.assertEqual({i["RepoTags"][0] for i in docker.images.values()}, {"lab-base:1", "kept:1"})
        self.assertEqual({n["Name"] for n in docker.networks.values()}, {"bridge", "host", "none", "lh-net-12001", "lh-net-12002"})
        changing = [one for one in docker.asked if one[0] != "GET"]
        self.assertFalse([one for one in changing if "force=1" in one[2] or "v=1" in one[2] or "/volumes" in one[1]])
        self.assertEqual([one for one in changing if "prune" in one[1]], [("POST", "/v1.44/build/prune", "all=1")])

    def test_what_came_into_use_in_between_stays(self):
        docker = self.docker
        for name in ("first", "second"):
            docker.container(name, size=GB)
        self.measured(first=GB, second=GB)

        def started(what, name):
            other = "second" if name == hexid("first") else "first"
            if hexid(other) in docker.containers:
                docker.containers[hexid(other)]["State"] = dict(Status="running", Running=True)

        docker.before = started
        job = self.tidy("first", "second")
        self.assertEqual((job["state"], len(job["removed"]), len(job["left"]), job["freed"]), ("complete", 1, 1, GB))
        self.assertEqual(len([one for one in docker.asked if one[0] == "DELETE"]), 1)

    def test_docker_has_the_last_word(self):
        self.docker.container("trial", size=GB)

        def started(what, name):
            self.docker.containers[name]["State"] = dict(Status="running", Running=True)

        self.docker.before = started
        job = self.tidy("trial")
        self.assertEqual((job["state"], job["removed"], job["freed"]), ("complete", [], 0))
        self.assertEqual(job["left"], [dict(kind="container", names=["trial"], said="container is running")])
        self.assertIn(hexid("trial"), self.docker.containers)

    def test_a_container_is_measured_before_it_goes(self):
        for name, size in (("first", 5 * GB), ("second", 2 * GB), ("third", 3 * GB)):
            self.docker.container(name, size=size)
        # One was measured, one before it ran for the last time, and Docker does not tell the size of the third.
        self.measured(first=5 * GB)
        real = self.docker.ask
        ask = lambda method, path, timeout=20: (500, dict(message="busy")) if path.endswith(hexid("third") + "/json?size=1") else real(method, path, timeout)
        with patch.object(cleanup, "ask", ask):
            job = self.tidy("first", "second", "third")
        self.assertEqual((job["state"], job["freed"], job["more"], len(job["removed"])), ("complete", 7 * GB, True, 3))
        self.assertEqual([one[1] for one in self.docker.asked if one[2] == "size=1"], ["/v1.44/containers/%s/json" % hexid("second")])

    def test_an_image_that_stays_keeps_all_its_names(self):
        self.docker.image("tool", ["tool:1", "host:5000/tool:2", "tool:latest"], digests=["tool@sha256:" + "e" * 64])
        # Another image is built on it while its names go.
        self.docker.before = lambda what, name: self.docker.image("built", ["built:1"], parent="tool") if name == "tool:latest" else None
        job = self.tidy("tool:1")
        self.assertEqual((job["state"], job["removed"], job["left"]), ("complete", [], [dict(kind="image", names=["host:5000/tool:2", "tool:1", "tool:latest"], said="image has dependent child images")]))
        self.assertEqual(sorted(self.docker.images[image_id("tool")]["RepoTags"]), ["host:5000/tool:2", "tool:1", "tool:latest"])

    def test_a_disk_without_any_room_can_be_cleaned_up(self):
        self.docker.container("trial", size=80 * GB)
        real = hotops.save

        def save(path, what):
            if hexid("trial") in self.docker.containers:
                raise OSError(errno.ENOSPC, "No space left on device")
            real(path, what)

        with patch.object(cleanup.threading, "Thread") as thread, patch.object(cleanup, "TRIED", [0]), patch.object(hotops, "save", save):
            cleanup.view()
            with self.assertLogs(level="ERROR"):
                thread.call_args.kwargs["target"]()
            # What was measured is shown although nothing could be written down.
            self.assertEqual(self.rows()["trial"]["bytes"], 80 * GB)
        with patch.object(hotops, "save", save):
            job = self.tidy("trial")
        self.assertEqual((job["state"], job["removed"], job["freed"]), ("complete", [dict(kind="container", names=["trial"])], 80 * GB))
        # Any other fault of the disk ends it before something goes.
        self.docker.container("next")
        key = self.rows()["next"]["key"]
        with patch.object(hotops, "save", side_effect=OSError(errno.EROFS, "Read-only file system")), self.assertRaises(OSError):
            cleanup.submit(dict(picks=key, ack_delete="yes"))
        self.assertFalse(hotops.JOB_LOCK.locked())

    def test_networks_that_become_free_in_between_were_not_chosen(self):
        name = "old-haneul-merge-" + TASK
        self.docker.container(name, networks=("h-net-1",))
        for one in ("h-net-1", "ov-1"):
            self.docker.network(one)
        self.write("jobs/" + TASK, id=TASK, lab="vision", kind="layout", state="complete", retained=[name])
        job = self.tidy(name, "ov-1")
        self.assertEqual((len(job["removed"]), job["left"]), (2, []))
        self.assertIn("h-net-1", {n["Name"] for n in self.docker.networks.values()})

    def test_a_line_that_went_only_in_part_is_written_down_as_it_is(self):
        docker = self.docker
        for name in ("ov-1", "ov-2", "ov-3"):
            docker.network(name)
        # A container comes to one of the networks right after the first is gone.
        docker.before = lambda what, name: hexid("late") in docker.containers or docker.container("late", state="running", networks=("ov-2",))
        job = self.tidy("ov-1")
        self.assertEqual((job["state"], job["total"], job["done"], job["freed"]), ("complete", 3, 3, 0))
        self.assertEqual((job["removed"], job["left"]), ([dict(kind="network", names=["ov-1", "ov-3"])], [dict(kind="network", names=["ov-2"], said="network has active endpoints")]))
        self.assertEqual({n["Name"] for n in docker.networks.values()} & {"ov-1", "ov-2", "ov-3"}, {"ov-2"})

    def test_what_a_task_put_aside_goes_as_a_whole_or_not_at_all(self):
        names = sorted("old-%s-merge-%s" % (user, TASK) for user in ("haneul", "bada", "sol"))
        for name in names:
            self.docker.container(name)
        self.measured(**{name: GB for name in names})
        self.write("jobs/" + TASK, id=TASK, lab="vision", kind="layout", state="complete", retained=names)
        row = self.rows()[names[0]]
        self.assertEqual((row["names"], row["ids"], row["bytes"]), (names, [hexid(name) for name in names], 3 * GB))
        self.docker.containers[hexid(names[1])]["State"] = dict(Status="running", Running=True)
        self.assertEqual(list(cleanup.remove(row)), [([name], False, 0, "") for name in names])
        self.assertFalse([one for one in self.docker.asked if one[0] == "DELETE"])
        # Somebody removed one by hand in the meantime: the others go, and it brought nothing here.
        self.docker.containers[hexid(names[1])]["State"] = dict(Status="exited", Running=False, FinishedAt=STOPPED)
        del self.docker.containers[hexid(names[2])]
        self.assertEqual(list(cleanup.remove(row)), [([names[0]], True, GB, ""), ([names[1]], True, GB, ""), ([names[2]], True, 0, "")])

    def test_a_fault_ends_the_work_and_the_record_names_the_rest(self):
        for name in ("ov-1", "ov-2"):
            self.docker.network(name)
        self.docker.container("trial")
        self.docker.image("tool", ["tool:1"])
        self.docker.cache = [dict(Size=GB, Shared=False, InUse=False)]
        real = self.docker.ask

        def ask(method, path, timeout=20):
            return (500, dict(message="device or resource busy")) if method == "DELETE" and path.endswith(hexid("net ov-2")) else real(method, path, timeout)

        with patch.object(cleanup, "ask", ask), self.assertLogs(level="ERROR"):
            job = self.tidy("trial", "tool:1", "ov-1", "cache")
        self.assertEqual((job["state"], job["message"], job["done"]), ("failed", "Docker가 삭제하지 못했습니다.", 3))
        self.assertEqual(job["removed"], [dict(kind="container", names=["trial"]), dict(kind="image", names=["tool:1"]), dict(kind="network", names=["ov-1"])])
        self.assertEqual(job["left"], [dict(kind="network", names=["ov-2"], said="device or resource busy"), dict(kind="cache", names=[])])

    def test_an_image_below_that_is_still_needed_keeps_its_place(self):
        # A nameless image goes along with the one made from it, but not one that a waiting lab names.
        for plan, how in ((None, "force=0&noprune=0"), (image_id("below"), "force=0&noprune=1")):
            self.docker.image("below")
            self.docker.image("top", ["top:1"], parent="below")
            if plan:
                self.write("plans/new", id="new", source_image_id=plan)
            self.docker.asked.clear()
            list(cleanup.remove(self.rows()["top:1"]))
            self.assertEqual([one[2] for one in self.docker.asked if one[0] == "DELETE"], [how])

    # ------------------------------------------------------------ small things
    def test_every_docker_is_asked_in_a_way_it_understands(self):
        for newest, asked in (("1.41", "/v1.41"), ("1.44", "/v1.44"), ("1.46", "/v1.44"), ("1.54", "/v1.44"), ("1.100", "/v1.44"), ("1.9", "/v1.9")):
            with patch.object(cleanup, "ask", return_value=(200, dict(ApiVersion=newest))):
                self.assertEqual(cleanup.version(), asked)

    def test_moments(self):
        self.assertEqual(cleanup.moment("2026-12-24T05:02:11.123456789Z"), cleanup.moment("2026-12-24T14:02:11+09:00"))
        self.assertEqual({cleanup.moment(text) for text in ("0001-01-01T00:00:00Z", "", None, "soon")}, {None})

    def test_one_container_that_is_gone_does_not_hide_the_others(self):
        self.docker.container("trial")
        self.assertEqual([c["Name"] for c in hotops.inspect_all([hexid("trial"), "0" * 64])], ["/trial"])
        self.assertEqual(hotops.inspect_all([]), [])
        lost = subprocess.CalledProcessError(1, "docker", "[]", "Cannot connect to the Docker daemon")
        with patch.object(hotops, "run", side_effect=lost), self.assertRaises(subprocess.CalledProcessError):
            hotops.inspect_all(["1" * 64])

    def test_looking_is_no_work_and_removing_is(self):
        self.assertIn("docker_disk", session_worker.READS)
        self.assertNotIn("disk_cleanup", session_worker.READS)
        with patch.object(broker, "audit") as audit, patch.object(cleanup, "view", return_value={}), patch.object(cleanup, "submit", return_value={}):
            self.assertTrue(broker.process_request(dict(action="docker_disk"))["ok"])
            audit.assert_not_called()
            broker.process_request(dict(action="disk_cleanup"))
            audit.assert_called_once_with("disk_cleanup", None, None, "ok", None)
        self.assertEqual(activity_view.ACTIONS["disk_cleanup"], ("container", "디스크 정리"))
        self.assertEqual(activity_view.JOBS["disk_cleanup"], "cleanup")


if __name__ == "__main__":
    unittest.main()
