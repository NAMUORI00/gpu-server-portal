import copy, json, pathlib, sys, tempfile, unittest
from unittest.mock import DEFAULT, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import reconfigure, recovery


class Reconfiguration(unittest.TestCase):
    def test_gpu_payload_preserves_data_and_image(self):
        original = dict(
            Id="a" * 64,
            Image="sha256:old",
            Config=dict(
                Image="tag", Env=["HOME=/home/research", "NVIDIA_VISIBLE_DEVICES=old"]
            ),
            HostConfig=dict(
                Devices=[
                    dict(
                        PathOnHost="/dev/nvidia7",
                        PathInContainer="/dev/nvidia7",
                        CgroupPermissions="rw",
                    ),
                    dict(
                        PathOnHost="/dev/nvidiactl",
                        PathInContainer="/dev/nvidiactl",
                        CgroupPermissions="rw",
                    ),
                ],
                DeviceRequests=[],
                Binds=["/data:/home/research"],
                PortBindings={"2222/tcp": [{"HostPort": "2200"}]},
                Memory=5000,
            ),
            NetworkSettings=dict(Networks={}),
        )
        before = copy.deepcopy(original)
        p = reconfigure.payload(original, [0, 1], ["g0", "g1"])
        self.assertEqual(original, before)
        self.assertEqual(p["HostConfig"]["Binds"], original["HostConfig"]["Binds"])
        self.assertEqual(p["Image"], "sha256:old")
        self.assertEqual(p["HostConfig"]["Memory"], 5000)
        self.assertEqual(
            p["HostConfig"]["DeviceRequests"][0]["DeviceIDs"], ["g0", "g1"]
        )
        self.assertEqual(
            p["Env"], ["HOME=/home/research", "NVIDIA_VISIBLE_DEVICES=g0,g1"]
        )

    def test_legacy_recovery_does_not_stop_lab_service(self):
        with (
            patch.object(recovery.subprocess, "run") as sub,
            patch.object(recovery.hotops, "run") as run,
        ):
            sub.return_value.returncode = 0
            recovery.pause({"service": "h200-research.service"})
            self.assertEqual(
                run.call_args.args,
                (
                    "systemctl",
                    "stop",
                    "h200-research-recover.timer",
                    "h200-research-recover.service",
                ),
            )

    def test_acknowledgement_before_inventory(self):
        with (
            patch.object(
                reconfigure.hotops,
                "cfg",
                return_value={"labs": {"test": {"gpu": "g0"}}, "write_labs": ["test"]},
            ),
            patch.object(reconfigure, "inventory") as inv,
        ):
            with self.assertRaises(ValueError):
                reconfigure.apply({"lab": "test", "confirm": "test"})
            inv.assert_not_called()

    def test_fingerprint_changes_when_restarted(self):
        a = [{"Id": "a", "State": {"StartedAt": "one"}}]
        b = [{"Id": "a", "State": {"StartedAt": "two"}}]
        self.assertNotEqual(reconfigure.fingerprint(a), reconfigure.fingerprint(b))


class EnvironmentChange(unittest.TestCase):
    """What Docker is asked for when a laboratory gets another image."""

    def asked_for(self, users=(dict(name="alice"),), layout="separate", **rights):
        old = dict(
            Id="a" * 64,
            Name="/box",
            Image="sha256:old",
            State=dict(Running=False, StartedAt="one"),
            Config=dict(Env=[]),
            HostConfig=dict(ReadonlyRootfs=True, SecurityOpt=[], Devices=[]),
            Mounts=[],
            NetworkSettings=dict(Networks={}),
        )
        spec = dict(gpu="g0", index=0, users=[dict(user, container="box") for user in users], account_layout=layout)
        config = dict(labs=dict(alpha=spec), write_labs=["alpha"], write_gpus=["g0"])
        request = dict(
            lab="alpha",
            confirm="alpha",
            ack_downtime="yes",
            ack_recreate="yes",
            gpu_selection="0",
            expected_fingerprint=reconfigure.fingerprint([old]),
        )
        wanted = []

        def engine(method, path, body=None):
            if "/containers/create?" in path:
                wanted.append(body)
            return dict(ApiVersion="1.47", Id="b" * 64)

        def made(number):
            return dict(old, Id=number, Image="sha256:new", HostConfig=wanted[-1]["HostConfig"])

        hot = reconfigure.hotops
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.multiple(hot, STATE=pathlib.Path(folder), ETC=pathlib.Path(folder)),
            patch.object(hot, "cfg", side_effect=lambda: copy.deepcopy(config)),
            patch.object(hot, "authorize", return_value=(config, spec, spec["users"][0], old)),
            patch.object(hot, "obj", side_effect=made),
            patch.object(hot, "run", return_value='[{"Config": {"Env": []}}]'),
            patch.object(reconfigure, "inventory", return_value={0: dict(uuid="g0", util=0, used=0)}),
            patch.multiple(reconfigure.maintenance, validate=DEFAULT, engine=engine),
            patch.multiple(recovery, pause=DEFAULT, install=DEFAULT, resume=DEFAULT),
        ):
            reconfigure.apply(
                request,
                images=dict(box="sha256:new"),
                lock_owned=True,
                source_image="nvidia/cuda:new",
                **rights,
            )
            self.recorded = json.loads((pathlib.Path(folder) / "policy.json").read_text())["labs"]["alpha"]
        self.assertEqual(len(wanted), 1)
        return {k: wanted[0]["HostConfig"][k] for k in ("SecurityOpt", "ReadonlyRootfs")}

    def test_ordinary_users_gain_no_rights(self):
        self.assertEqual(
            self.asked_for(),
            dict(SecurityOpt=["no-new-privileges:true"], ReadonlyRootfs=True),
        )

    def test_passwd_may_raise_its_rights_when_no_other_program_can(self):
        self.assertEqual(self.asked_for(only_passwd=True), dict(SecurityOpt=[], ReadonlyRootfs=True))

    def test_the_record_names_whoever_has_sudo_afterwards(self):
        people = [dict(name="alice"), dict(name="bob", root_access=True), dict(name="carol", root_access=False)]
        for users, layout, right, admins in [
            (people, "shared", True, {"bob"}),
            (people[::2], "shared", True, {"alice"}),
            (people, "shared", False, set()),
            (people, "separate", True, {"alice", "bob", "carol"}),
            (people, "separate", False, set()),
        ]:
            with self.subTest(layout=layout, right=right, admins=admins):
                self.asked_for(users, layout, root_access=right)
                shown = {user["name"] for user in self.recorded["users"] if reconfigure.permissions.describe(self.recorded, user, dict(HostConfig={}))["container_sudo"]}
                self.assertEqual((shown, self.recorded["root_access"]), (admins, right))

    def test_container_administrators_can_use_sudo_and_change_the_system(self):
        self.assertEqual(self.asked_for(root_access=True), dict(SecurityOpt=[], ReadonlyRootfs=False))
