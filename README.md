# GPU Server Portal

**A visual control room for shared GPU research servers.**

[한국어](README.ko.md) · [Architecture](docs/ARCHITECTURE.md) · [Operations](docs/OPERATIONS.md) · [HTTPS](docs/HTTPS.md)

The portal maps a GPU server into laboratories, accounts and shared storage. Open a lab to inspect its accounts, adjust supported resource limits, browse official NVIDIA image tags, create live file backups, or save an access guide for its accounts as a PDF in English or Korean.

## Features in 0.6

- Overview of the server with the GPUs wired to their laboratories, and a page for each laboratory.
- New laboratory provisioning and separate account containers sharing lab storage.
- Accounts of a shared container, also those that were made inside it: password, SSH, administrator right, backup and deletion.
- Confirmed GPU reassignment, official NVIDIA image replacement and environment recreation with persistent data preservation and rollback records.
- CPU/memory limits, online storage growth for managed ext4 loop devices and live file backups.
- User/path storage accounting: allocated blocks, hidden caches, ranked paths and explicit partial results, with low-priority cached scans.
- CPU, memory, GPU, network packet/byte and runtime metrics every one, two or five minutes. How long records stay and from when on disks, network use and temperature are pointed out can be set as well.
- Network use, highest speed and its time per laboratory and per account, also for accounts that share one container; heavy use is noted among the server alerts.
- Disk cleanup: what images, containers, volumes and build cache take on the server's disk, what of it nothing uses any more, and removing that after a confirmation.
- Process names and status-change events; no command arguments, packet payloads or file contents are collected by monitoring.
- English/Korean UI and access PDFs generated from registered configuration. Passwords are excluded from PDFs.

## Operational boundaries

GPU and base-image changes require confirmed environment recreation and interrupt running tasks. Memory reduction requires a restart; removing resource limits can require recreation. Persistent bindings are preserved, and writable roots are snapshotted for same-environment recreation. Other labs are not restarted. Host Docker/NVIDIA services are not restarted by these actions.

Disk cleanup offers only what nothing uses: containers that are off and belong to no lab, the originals a finished change put aside, and unused images, networks and build cache. Laboratory containers, running containers and volumes are listed with the reason and stay. See [operations](docs/OPERATIONS.md#disk-cleanup).

Official image updates can grant container-local sudo when selected. Researchers do not receive the host Docker socket or host administrator access. Shared-kernel containers are not virtual machines.

Live backups are not application-consistent snapshots. They include sensitive configuration and stay root-readable. Restoration remains an operator-reviewed procedure. See [observability](docs/OBSERVABILITY.md) for collection, retention and attribution limits.

## Install

Supported runtime: Linux, systemd, Docker, NVIDIA driver + NVIDIA Container Toolkit, Python 3.10–3.12 and its venv module. Ubuntu 22.04 / x86-64 was used for live verification. Other hosts require validation before enabling mutations.

```sh
sudo python3 install.py --check
sudo python3 install.py
```

The setup prompts for the administrator, listen IP, port, backup directory and GPU indexes allowed for changes. Leave the GPU list empty for monitoring-only use. It installs two dedicated services, then you register existing environments in the browser.

Source installs resolve pinned dependencies from PyPI. The downloadable package includes Linux x86-64 / CPython 3.10 wheels for offline dependency installation. No GPU workload image is downloaded automatically.

For network access, choose the server's specific internal IP. The setup then makes a certificate, and the dashboard speaks HTTPS there. Every PC has to be told once to trust it; the setup prints how. With the default 127.0.0.1, only an SSH tunnel leads to the dashboard. See [HTTPS](docs/HTTPS.md).

## Update

```sh
sudo python3 install.py --update
```

Only the portal's own services are restarted. Server-specific settings under `/etc/h200-console` are preserved. The previous application is retained under `/opt/h200-console/app.backup-*`. The installer is an interactive CLI wizard; there is no unauthenticated browser setup endpoint.

An installation from before HTTPS goes on in plain HTTP until `sudo python3 /opt/h200-console/app/certificate.py` has been run once.

## Development

```sh
python3 -m unittest discover -s tests -v
node --check app/static/console.js
```

The control broker runs as root behind an owner-restricted Unix socket. The web process runs as a dedicated non-login account. Every live mutation of a laboratory checks both lab and GPU allowlists. The disk cleanup removes only what nothing uses, and a stopped container outside the laboratories holds no GPU. No user-provided shell command is accepted. See [security notes](SECURITY.md) before extending control actions.

## Validation scope

Validated on one live H200 host: bilingual UI/PDFs, isolated GPU-0 account creation, official image replacement, writable-root preservation, resource-limit changes and rollback. Monitoring and storage accounting read existing research environments without changing container IDs or start times. Fresh-host installation, full-host reboot recovery and every official image tag are not claimed. See [validation](docs/VALIDATION.md).

## License

MIT. Bundled Nanum Gothic font: SIL Open Font License; see `app/fonts/OFL.txt`. Third-party Python wheels retain their upstream licenses.

### Laboratory account layout

New laboratories group individual user containers under one laboratory. Each user has a separate SSH port and private home. GPUs and the total storage allocation are shared at laboratory level; `/shared` provides an explicit common directory. Account creation does not restart existing users. Existing shared-container laboratories are supported, with guarded migration under environment management. System-image changes require a separate snapshot workflow before migration.

Existing laboratories can explicitly consolidate compatible personal containers with **Merge containers** on the page of their containers. The selected SSH port becomes common to all laboratory accounts. Personal homes remain permission-isolated. Active workloads and incompatible system images/settings block conversion; old containers are retained for recovery. Once shared, account creation uses the existing container without restarting members.

Shared laboratories configured with the optional `native_etc` account backend support both standard Linux `passwd` and dashboard password changes. Dashboard operations use native account tools, not independent copies of password records. `/etc` is persisted under the laboratory's administrator-only storage; ordinary users can change only their own passwords. Accounts that an administrator makes, changes or removes inside such a container [show on the dashboard by themselves](docs/OPERATIONS.md#accounts-of-a-shared-container) and can be managed there like all others. Backends are configured per laboratory, leaving existing laboratories unchanged.
