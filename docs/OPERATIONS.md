# Operations

## Services and paths

- `h200-console-web.service`: administrator UI, dedicated non-login user.
- `h200-console-broker.service`: bounded host operations.
- `/etc/h200-console/web.json`: session secret, Linux authentication mode, optional guide defaults.
- `/etc/h200-console/policy.json`: lab definitions, GPU/lab mutation allowlists, backup directory.
- `/etc/h200-console/https`: certificate and keys for [HTTPS](HTTPS.md).
- `/var/lib/h200-console/audit.jsonl`: operation outcome metadata, never request bodies/passwords.
- `/var/lib/h200-console/jobs`: outcomes of backups, clean-ups and other work in the background.

```sh
systemctl status h200-console-web.service h200-console-broker.service
journalctl -u h200-console-web.service -u h200-console-broker.service --since today
```

An operator can review policy changes as root. The UI cannot grant itself access to a protected GPU. A GPU's presence in a lab is not sufficient: both allowlists must authorize the mutation.

## Backups

Each backup directory contains per-container rootfs TAR archives, a persistent-storage TAR, metadata and a SHA-256 manifest. Docker exports exclude mounted data, so the persistent-storage archive is required. Files are root-readable and may contain credentials. Never commit them to source control.

These are live best-effort backups, not memory checkpoints or transaction-consistent snapshots. Verify the SHA-256 manifest and inspect TAR listings before relying on a copy. Preserve the image/runtime configuration in metadata when planning recovery. Restore into a separately reviewed maintenance workflow; this release deliberately provides no automatic restore that would recreate or replace a container.

## Going back to an earlier version

An update keeps the replaced application as a whole folder (`install.py --update`: `/opt/h200-console/app.backup-*`). Put it back as a whole. Files copied over the newer ones would leave some of those behind.

```sh
kept=<the kept folder>
copy=<an empty folder for a copy of the records>
ls -d "$kept/broker.py" "$copy" &&
mkdir -p /run/h200-console &&
flock --verbose -n /run/h200-console/management.lock systemctl stop h200-console-web.service h200-console-broker.service &&
cp -a /var/lib/h200-console/telemetry.sqlite3* "$copy" &&
mv /opt/h200-console/app /opt/h200-console/app.newer-$(date +%Y%m%d%H%M%S) &&
cp -a "$kept" /opt/h200-console/app &&
systemctl start h200-console-broker.service h200-console-web.service &&
echo "The earlier version was started. Sign in to see that it runs."
```

Fill in the two folders and run the block in a root shell (`sudo -i`), because only root can read the records. Each line runs only after the one before it succeeded. If the last line does not appear, the dashboard may be off: correct the cause and run the block again, with a new empty folder for the copy. No lab container is touched, and every administrator signs in again.

While admin work is running, `flock` says `failed to get lock` and nothing is stopped or changed. Stopping the broker would break that work off, and a lab whose container is being changed could then stay off. Repeat the block when the work has ended.

Leave the records in `/var/lib/h200-console` as they are: the earlier version goes on with the same file. The copy is only for what that version deletes, and it is complete only together with its `-wal` file.

A version from before the history settings differs in this:

- It counts more than 3 minutes between two samples as a gap. If the interval is 5 minutes, set it to 1 minute at least a day before you go back. Otherwise the table of labs and accounts shows no CPU, memory or GPU use for the last 24 hours. Single days that were measured every 5 minutes show none until their samples are deleted, usually after 7 days.
- It has one period for summaries and alerts. With its first sample, right after the start, it deletes alerts that are older than the period of the summaries.
- It shows alerts about disks and network with its own fixed limits, and clean-ups as plain admin work.
- Its "Change retention" dialog does not offer 365 days, and saving there drops the other history settings. A period of 365 days that is already set stays in force until something is saved there.

A version from before HTTPS answers in plain HTTP, over the network as well, and passwords cross it readable. Browsers that ask for the `https://` address get no answer meanwhile. Leave `/etc/h200-console/https` where it is: with the newer version HTTPS is back, and the PCs need nothing.

A version from before the Linux sign-in, v0.5.1 for example, also needs `username` and `password_hash` back in `/etc/h200-console/web.json`. The update removed them and kept no copy; see [Linux authentication](LINUX-AUTH.md).

## Network and administrator authentication

The dashboard uses host Linux PAM authentication and the actual sudo policy. It does not maintain an administrator password hash. Management workers are launched by sudo under the authenticated account; audit records identify the administrator. See [Linux authentication](LINUX-AUTH.md). Over the network the dashboard speaks [HTTPS](HTTPS.md) as soon as it has a certificate. Until then it answers in plain HTTP, and only an SSH tunnel or a TLS reverse proxy on the server keeps the passwords unread. Configure exact trusted hostnames via `H200_TRUSTED_HOSTS`; do not use a wildcard.

## Known limitations

- GPU changes and official base-image replacements require confirmed recreation, not hot swapping.
- New accounts receive separate containers sharing laboratory storage capacity. Existing accounts are not restarted.
- Official image compatibility depends on the selected tag and host driver; preparation failure leaves existing containers running.
- No backup retention scheduler, download endpoint or automated restore.
- No fresh-host installation validation beyond preflight on the tested server.

## Environment maintenance

The page of a laboratory's container (Containers, then its row) supports an explicitly confirmed single-user restart and same-configuration recreation. Both interrupt running work, SSH sessions, memory and temporary files. Persistent storage bindings remain unchanged. GPU reassignment and official image replacement have separate review screens. Storage paths are displayed without migration.

Recreation pins the current image digest and preserves the inspected configuration, ports, GPU, mounts and resource limits. Writable roots are snapshotted before same-image or GPU recreation. Volumes outside the lab storage, multi-user containers and static IP configurations require a separate migration. The old container is stopped and retained with a rollback suffix until an administrator removes it under [Disk cleanup](#disk-cleanup); it is excluded from registration candidates. Creation or verification failure triggers rollback. Root-only records under `/var/lib/h200-console/maintenance` retain the original configuration. If the broker or host itself fails mid-operation, inspect these records; crash recovery is not automatic. Retained containers share persistent files and do not constitute backups.

In a laboratory with the `native_etc` backend an image replacement also exchanges the `/etc` on the laboratory's disk. [NATIVE-MERGE.md](NATIVE-MERGE.md) tells what is kept and where the old folder stays, and what becomes of the accounts when such a laboratory is split.

## Disk cleanup

The page Containers, Disk cleanup shows what Docker keeps on the server's own disk. The disks of the laboratories lie elsewhere and are not touched by it. The server decides what is offered (`app/cleanup.py`), and makes the list again right before each removal:

- A container is offered when it is off, belongs to no laboratory and is named by no unfinished task, waiting laboratory or recovery manifest. The originals that a merge, split or change put aside are offered together once that task is recorded as complete and its laboratory runs.
- While a registered container is missing under its name, every other container of that laboratory stays: one of them may be the one that is missing. Its label or its mounts below the laboratory's storage tell whose it is. This is what `docker rename` on the server leads to; give the container its registered name back.
- An image is offered when no container uses it, running or not, no other image is built on it, and it does not hold a name that a laboratory's container was made with.
- Networks that no container names and build cache that no image shares are offered as one line each.
- Volumes, laboratory containers and running containers are never offered. What belongs to a laboratory is offered only while both allowlists authorize changes to it, and nothing at all is offered without a GPU in `write_gpus`. A stopped container outside the laboratories holds no GPU, so it is offered whatever GPU it was made for.

Docker is never asked to use force and volumes are never removed along with a container, so Docker itself refuses whatever came into use in between. An image that stays keeps all its names. A removal cannot be undone. Its record under `/var/lib/h200-console/jobs` names everything that was removed, had to stay or was not reached, with Docker's own words about it.

The sizes of containers and volumes are measured in the background when the page is open and the last measurement is older than 15 minutes; a container that is new or was stopped since then is measured alone, and so is one on its own page and right before it is removed if its size is not known yet. Docker does not measure volumes with mount options of their own. The size of an image counts only the layers that no other image shares.

A clean-up also works while the disk has no free byte. The audit line then stands in the system log only, and the record of the clean-up follows as soon as there is room.

## Operational scope

The deployment allowlists authorize normal administrator operations. Test restrictions belong to the verification procedure, not production feature flags. Authorize each registered laboratory and the intended GPU UUIDs in policy.json. Authentication, target confirmation, current-state checks, persistent mount validation and rollback remain enforced. Never test mutations against active research workloads.

GPU and image operations pause the recovery timer, retain original containers and replace only the selected laboratory. The installed recovery manifest subsequently starts existing stopped containers after mount validation; it does not recreate missing containers. It also restarts intentionally stopped containers while the timer is enabled.

## Permission profiles

`app/permission_profiles.json` is the versioned capability catalogue. The environment replacement form submits a profile ID; the broker validates it and applies container sudo through the existing guarded image preparation/recreation path. Host Docker access is not a selectable capability. Access sheets derive their permission row from policy plus inspected isolation flags, not editable free-text defaults. In laboratories with the `native_etc` backend the standard profile leaves `passwd` as the only setuid program of the image; [NATIVE-MERGE.md](NATIVE-MERGE.md) says why. Where several accounts share a container, the administrator profile gives sudo to those that the policy names as administrators, or to the first account when it names none; the page shows their names before the change. Where a container has account files of its own, its sudo rules are read as well ([below](#accounts-of-a-shared-container)); elsewhere policy inspection is not a probe of manually modified in-container sudoers files. Existing system packages are replaced in this workflow, so permission-only live editing is not claimed.

## Accounts of a shared container

In a laboratory with the `native_etc` backend the administrators of the container can make, change and remove accounts with the usual commands. The dashboard follows them. With every sample, before every change and whenever the accounts page is opened, it reads the account files and the sudo rules on the laboratory's disk. It runs nothing in the container for that and changes no account by itself.

- A new account comes onto the list with the time it was first seen, and its use is measured from then on. It counts when it has a password, is in the group `orvia-research`, or can sign in and has a number (UID) of 1000 or more. Accounts that only came with the image do not. At most 100 accounts of each laboratory come onto the list this way. The page shows the system's own accounts under a filter of their own.
- An account that was removed stays on the list as missing. It can be made again with the number it had, or be taken from the list. One that had come from the container leaves the list by itself once its folder is gone as well, unless somebody wrote down more about it than its name.
- The server alerts note both, and every administrator right that was given or taken in the container.

The SSH server lets in only members of `orvia-research`. This makes an account in the container that can use SSH at once; for any other one SSH can be turned on on its page:

```
useradd -m -s /bin/bash -G orvia-research <ID>
passwd <ID>
```

The page of an account offers the same whoever made it: password, SSH, administrator right (sudo), backup and deletion. It also names what keeps an account from being managed fully, and puts it right:

- A number that another account has too, that is root's or that lies in the system's range: the account gets a new one, and so do the files in its folder. Until then the use of both counts for one of them.
- A folder that is missing, belongs to another number or lies elsewhere: the account gets one at `/home/<ID>`, the only place that is measured and backed up. A folder that is moved leaves a link behind, because programs such as Conda environments keep their path.

Every change is made with the container's own commands and looked at afterwards, and it is taken back when a step fails. Three things stay with the administrators of the container: a sudo rule for several accounts at once or for everybody with SSH, an ID with characters that an address cannot hold, and a file or link that stands where a folder should be. root, nobody and the system accounts of the image can get a password but cannot be deleted.

With the standard profile sudo has no effect, whatever the rules say, because nothing in such a container may become root. The page says so and leads to the change of the environment.

Containers that were merged by an earlier version ask for the account they were made with at every start and end without it. When an account is missing or about to be deleted, the dashboard takes these lines out of `.admin/shared/entrypoint.sh` on the laboratory's disk. The container reads that file only when it starts.
