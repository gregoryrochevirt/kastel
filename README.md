# kastel

> ***"Artificial intelligence is amazing — don't trust it."***
> kastel was written with the help of an AI: for all its talents, it sometimes gets things wrong, just like humans.
> Test your restores — kastel does it for you, every day 😊

**kastel is a backup and recovery appliance for VMware vSphere virtual machines**, delivered as an OVA (Debian 13
"trixie") and managed from its own HTTPS web interface, its REST API or a vSphere Client plugin. Every backup point
can be booted automatically on an isolated network to prove it is restorable: kastel shows the **proven RPO** next to
the nominal one.

Version **0.1.0** — licence **AGPL-3.0-or-later** (see `LICENSE`). Name homonym: the KASTEL research institute of the
Karlsruhe Institute of Technology, unrelated.

## Screenshots

Taken from a demo instance with sample data (light and dark themes, English and French interface).

| | |
|---|---|
| ![Dashboard](docs/screenshots/dashboard-dark-en.png) | ![Architecture](docs/screenshots/architecture-light-en.png) |
| **Dashboard**: protected VMs, nominal and proven RPO, sessions, alerts and repositories at a glance. | **Architecture**: live diagram of the installation with its real values (vCenter, appliance, repositories, isolated test network). |
| ![Virtual machines](docs/screenshots/vm-detail-light-fr.png) | ![SLA](docs/screenshots/sla-dark-en.png) |
| **Virtual machines** (French UI): SLA inherited from a folder, a tag or the VM itself, RPO and restore points of each VM. | **SLA**: declarative policy (frequency, retention, repository, restorability test) assigned to a folder, a tag or a VM. |
| ![File search](docs/screenshots/file-search-light-en.png) | ![Point browsing](docs/screenshots/point-browsing-dark-fr.png) |
| **File search**: global search across the file index of every point, with all versions of each file. | **Point browsing** (French UI): a point mounted read-only, volumes (LVM, partitions), download or restore to a VM. |
| ![Session log](docs/screenshots/session-log-light-en.png) | ![Ports](docs/screenshots/ports-dark-en.png) |
| **Sessions**: detailed log of a backup (snapshot, hot-add, changed blocks, file index). | **Ports**: every network flow of the appliance, for the firewalls. |
| ![About](docs/screenshots/about-light-fr.png) | |
| **About** (French UI): version, authors, licence and source code. | |

## Features (0.1)

- **VM backup**: snapshot with VMware Tools quiescing, Changed Block Tracking, incremental-forever; the frozen disk
  is hot-added read-only to the appliance (no VDDK, see below).
- **Open repository format** on NFS (kstore ZFS or any NFS server): content-addressed 1 MiB blocks, deduplicated,
  zstd-compressed, encrypted (XChaCha20-Poly1305, Argon2id key derivation, keyed BLAKE3 ids). Fully documented in
  [docs/format-depot.md](docs/format-depot.md); the `kastel` engine binary restores without the appliance.
- **Declarative SLAs**: frequency, start window, retention (last N points and/or D days, the last verified point is
  always kept), target repository, test cadence; assigned to a VM, a VM folder / datacenter or a **vCenter tag**.
  Effective SLAs are mirrored as tags (category `kastel-sla`).
- **Full VM restore** to any host / datastore / network (OVF import through an NFC lease, streamed VMDK).
- **File-level restore**: browse a point without restoring it (FUSE + read-only loop devices, built-in LVM2 parser,
  ext4, XFS, NTFS, FAT), **global file search** across all indexed points, download as zip (modes, dates, NTFS security
  descriptors) or tar.gz (numeric owners, modes, extended attributes, POSIX ACLs), or restore back into a VM through VMware Tools (Linux and
  Windows, keep / overwrite / skip).
- **Automatic restore test**: restore on an isolated port group (refused if it has an uplink), wait for VMware
  Tools, ping the guest from the appliance's isolated NIC, delete the test VM, mark the point *verified*.
- **Security**: HTTPS, local accounts with mandatory TOTP, OIDC (PKCE), named API tokens, 3 roles (reader /
  operator / admin), SHA-256 hash-chained audit log forwarded to syslog (RFC 5424), secrets encrypted at rest,
  pinned vCenter certificate.
- **Single configuration file** (`format: kastel-config`), JSON schema in
  [docs/kastel-config.schema.json](docs/kastel-config.schema.json): export, diff, apply, zero-touch first boot.
- **vSphere Client remote plugin** served by the appliance (see [docs/plugin-vcenter.md](docs/plugin-vcenter.md)).
- Web UI in English and French, light / dark theme following the system, live architecture diagram.

## Why no VDDK

Broadcom's VDDK licence forbids redistribution without a partner agreement, which rules it out of an AGPL
appliance. kastel reads disks by hot-add (the appliance must run on a host that sees the datastores of the protected
VMs) and writes them back through NFC leases. Details and sources: [docs/decision-vddk.md](docs/decision-vddk.md)
(French).

## Architecture

| Part | Language | Role |
|---|---|---|
| `engine/` | Rust | `kastel` binary: repository, backup of a block device by changed areas, restore (raw, streamOptimized VMDK, HTTP upload), OVF descriptor, FUSE mount, gc, check |
| `server/kastel/` | Python 3 (FastAPI, pyVmomi) | controller: API, UI, scheduler, vSphere operations, hot-add, file index (SQLite FTS5), restore tests |
| `plugin/` | Angular / Clarity | vSphere Client remote plugin |
| `appliance/` | shell | OVA build (mmdebstrap, GRUB EFI, streamOptimized VMDK, OVF properties) |

Diagrams: [docs/architecture.html](docs/architecture.html).

Size of the heavy dependencies: engine binary 3.7 MiB (zstd, rustls/ring and clap are the largest parts); OVA
about 300 MiB (Debian base, kernel, Python, pyVmomi).

## Ports

| From → to | Port | Protocol | Purpose |
|---|---|---|---|
| browser, vCenter → appliance | 443 | TCP | web UI, API, vSphere Client plugin |
| admin workstation → appliance | 22 | TCP | SSH, only if a key is given at deployment |
| appliance → vCenter | 443 | TCP | vSphere API (pinned certificate) |
| appliance → ESXi hosts | 443 | TCP | NFC restore, guest file transfers |
| appliance → kstore repository | 2049 | TCP | NFS 4.2 / 4.1 only (no rpcbind, no mountd) |
| appliance → DNS / NTP | 53 / 123 | UDP (+TCP for DNS) | name resolution, time |
| appliance → syslog, OIDC | 514 / 443 | UDP or TCP / TCP | optional |
| appliance test NIC → test VM | — | ICMP | restore test on an isolated port group |

Full table, one diagram per deployment layout and ready-to-copy firewall rules: [docs/ports.html](docs/ports.html)
(also **Administration › Ports** in the web UI).

## Install

1. Deploy `kastel-<version>.ova` on an ESXi host that sees the datastores of the VMs to protect. NIC 1: management
   network; NIC 2: an **isolated** port group (no uplink) for restore tests. OVF properties: host name, IP/prefix
   (empty = DHCP), gateway, DNS, NTP, optional enrolment code and SSH key.
2. Open `https://<address>/`; the console shows the certificate fingerprint and the enrolment code. The wizard
   creates the first administrator (password + TOTP).
3. Add the vCenter (certificate fingerprint pinned, optional datacenter scope), an NFS repository, SLAs and their
   assignments — or provide everything in one `kastel-config` file at deployment (`guestinfo.kastel.config`).

User documentation (French): [docs/installation.md](docs/installation.md), [docs/utilisation.md](docs/utilisation.md),
[docs/fichier-configuration.md](docs/fichier-configuration.md), [docs/plugin-vcenter.md](docs/plugin-vcenter.md).

## Standalone restore

The repository needs nothing but the `kastel` binary and the passphrase (or the exported key):

```sh
kastel --repo /mnt/depot --passphrase-file pass.txt points list
kastel --repo /mnt/depot --passphrase-file pass.txt export-ovf --vm <uuid> --point <id> --out ./restored
kastel --repo /mnt/depot --passphrase-file pass.txt mount --vm <uuid> --point <id> --mountpoint /mnt/point
```

## Build

```sh
appliance/build-ova.sh 0.1.0        # dist/kastel-0.1.0.ova, dist/kastel-0.1.0.kastel (update file), SHA256SUMS
cd server && python3 -m pytest tests -q
cd engine && cargo test --release
python3 tools/i18n/build-en.py      # static/i18n/en.json from tools/i18n/en.tsv (UI) and en-server.tsv (server messages)
python3 tools/i18n-check.py         # fails on any untranslated UI text, uncovered server message or one-language doc
```

Host packages: mmdebstrap, uidmap, e2fsprogs, fdisk, mtools, grub-efi-amd64-bin, qemu-utils, cargo, Node.js.

## Limits of 0.1

- vSphere only; the appliance must see the VM datastores (hot-add); no NBD transport.
- LVM thin, cache and RAID volumes, BitLocker and dynamic Windows disks are not browsable.
- The service runs as root (NFS, FUSE, loop and device-mapper mounts, addresses on the test NIC).
- REST calls to vCenter (tags) verify the pinned fingerprint before connecting, not on every request.

Changes (French): [CHANGELOG.md](CHANGELOG.md).

## Authors

Gregory Roche and Claude Code.

> Artificial intelligence is amazing — don't trust it.
>
> kastel was written with the help of an AI: for all its talents, it sometimes gets things wrong, exactly like humans do. Check your backups 😊

## License

kastel is free software, licensed under the **GNU Affero General Public License v3.0 or later**
(`AGPL-3.0-or-later`, full text in [LICENSE](LICENSE), also served by the appliance at `https://<address>/LICENSE`).
Source code: <https://github.com/gregoryrochevirt/kastel>. As required by AGPL section 13, the appliance's
**About** page (and the About panel of the vSphere Client plugin) links to the source code; the address can be
changed under **Administration › Settings › Source code** when you run a modified version.
