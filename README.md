# kastel

> ***"Artificial intelligence is amazing — don't trust it."***
> kastel was written with the help of an AI: for all its talents, it sometimes gets things wrong, just like humans.
> Test your restores — kastel does it for you, every day 😊

**kastel is a backup and recovery appliance for VMware vSphere virtual machines**, delivered as an OVA (Debian 13
"trixie") and managed from its own HTTPS web interface, its REST API or a vSphere Client plugin. Every backup point
can be booted automatically on an isolated network to prove it is restorable: kastel shows the **proven RPO** next to
the nominal one.

Version **0.3.1** — licence **AGPL-3.0-or-later** (see `LICENSE`). Name homonym: the KASTEL research institute of the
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

## Features (0.3)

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
- **File share backup** (NFS 4.x / 3 and SMB 3.x / 2.1, NAS and Windows file servers): incremental-forever into the
  same deduplicated repository, consistency through a Windows **VSS shadow copy requested over FSRVP** or the
  latest **NAS snapshot** visible in the share (`.zfs/snapshot`, `.snapshot`…), otherwise direct read with a
  changed-while-read check; permissions, owners, timestamps, extended attributes, POSIX / NFSv4 ACLs and the NTFS
  security descriptor are kept. Include / exclude paths, encrypted credentials, SLA scheduling and retention,
  restore of files, folders or the whole share to the original or another share, download, checksum verification,
  global search. Design: [docs/etude-partages-fichiers.md](docs/etude-partages-fichiers.md).
- **Automatic restore test**: restore on an isolated port group (refused if it has an uplink), wait for VMware
  Tools, ping the guest from the appliance's isolated NIC, delete the test VM, mark the point *verified*.
- **Security**: HTTPS, sign-in through Keycloak / OIDC (PKCE), **Active Directory (LDAPS, nested groups → roles)**
  or local fallback accounts with optional TOTP two-factor authentication (QR code), named API tokens, 3 roles
  (reader / operator / admin), SHA-256 hash-chained audit log forwarded to syslog (RFC 5424), secrets encrypted at
  rest, pinned vCenter certificate.
- **Administration** shared with the other appliances: Access & security, Settings, System (host name, time zone,
  NTP, management network, HTTPS certificate import / self-signed regeneration, restart / shut down), Updates,
  Configuration, Alerts (**alert e-mails** through an SMTP relay, Gmail, Microsoft 365 or Outlook.com, test e-mail),
  Logs (remote syslog, support bundle), Audit log, Ports, About; *My account* to change one's password and turn
  two-factor authentication on or off.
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
| appliance → NAS / Windows file servers | 445 / 2049 | TCP | SMB (and FSRVP for VSS), NFS 4 file shares (optional) |
| appliance → NAS (NFS 3 shares only) | 111 + mountd | UDP and TCP | rpcbind, mountd (optional) |
| appliance → syslog, OIDC | 514 / 443 | UDP or TCP / TCP | optional |
| appliance test NIC → test VM | — | ICMP | restore test on an isolated port group |

Full table, one diagram per deployment layout and ready-to-copy firewall rules: [docs/ports.html](docs/ports.html)
(also **Administration › Ports** in the web UI).

## Install

1. Deploy `kastel-<version>.ova` on an ESXi host that sees the datastores of the VMs to protect. NIC 1: management
   network; NIC 2: an **isolated** port group (no uplink) for restore tests.
2. OVF properties (labels in English or French, following the vSphere Client language):

   | Category | Key | Default |
   |---|---|---|
   | System | `kastel.hostname`, `kastel.ntp` | empty (appliance name; DHCP or Debian NTP servers) |
   | Network | `kastel.ip` (address/prefix, empty = DHCP), `kastel.gateway`, `kastel.dns`, `kastel.domain` | empty |
   | Administrator account | `kastel.admin_user` | `kastel-admin` |
   | | `kastel.admin_password` (at least 12 characters; empty = enrolment code on the console) | empty |
   | | `kastel.admin_totp` (two-factor authentication) | unchecked |
   | Maintenance | `kastel.ssh_key` (root, key only; empty = SSH closed) | empty |

3. Open `https://<address>/` (the console shows the address and the certificate fingerprint):
   - password given, TOTP unchecked: sign in with the user name and password;
   - password given, TOTP checked: sign in with the user name and password, scan the QR code (the secret is shown
     below it), enter the 6-digit code; every later sign-in asks for the code;
   - password empty: enter the enrolment code shown on the console, choose the user name and password, keep or
     clear "Enable two-factor authentication (TOTP)".
4. Add the vCenter (certificate fingerprint pinned, optional datacenter scope), an NFS repository, SLAs and their
   assignments — or provide everything in one `kastel-config` file at deployment (`guestinfo.kastel.config`).

Changing `kastel.admin_password` in the vApp options later has no effect: the account is created once.

### Forgotten password

1. Open the VM console and sign in with the console account `kastel-ops` (it takes the OVF administrator password
   at first boot, or the password typed in the setup wizard with the enrolment code, and follows an administrator's
   password change; after an update from 0.1.0 it takes the password of the first local administrator who signs in;
   it cannot sign in over SSH and may only run `kastel-ctl` with sudo).
2. Run `sudo kastel-ctl reset-admin`: the administrator password and TOTP secret are removed, open sessions are
   closed, a new enrolment code is written to the console banner and printed.
3. Open `https://<address>/` and create the account again with the enrolment code.

Root stays locked; there is no hidden access.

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
appliance/build-ova.sh 0.3.1        # dist/kastel-0.3.1.ova, dist/kastel-0.3.1.kastel (update file), SHA256SUMS
cd server && python3 -m pytest tests -q
cd engine && cargo test --release
python3 tools/i18n/build-en.py      # static/i18n/en.json from tools/i18n/en.tsv (UI) and en-server.tsv (server messages)
python3 tools/i18n-check.py         # fails on any untranslated UI text, uncovered server message or one-language doc
```

Host packages: mmdebstrap, uidmap, e2fsprogs, fdisk, mtools, grub-efi-amd64-bin, qemu-utils, cargo, Node.js.

## Limits of 0.3

- vSphere only; the appliance must see the VM datastores (hot-add); no NBD transport.
- File shares: no NAS vendor API (snapshots are used only when the NAS already exposes them in the share), no
  changed-file tracking from the NAS (each backup walks the tree), no SACL (audit entries) for SMB, no NDMP; Windows VSS (FSRVP) needs a domain-joined
  file server named by its DNS name (Microsoft requirement: a workgroup server refuses it and the backup falls back to a
  direct read); files
  unreadable by the share account are skipped and reported.
- LVM thin, cache and RAID volumes, BitLocker and dynamic Windows disks are not browsable.
- The service runs as root (NFS, FUSE, loop and device-mapper mounts, addresses on the test NIC).
- REST calls to vCenter (tags) verify the pinned fingerprint before connecting, not on every request.
- Alert e-mails: password authentication only (app password for Gmail / Microsoft 365), no OAuth 2.0, no scheduled
  report yet.
- Updates: uploaded `.kastel` file only (the *Check* button reads the latest GitHub release; no automatic download).
  The file carries the Debian packages added to the image since 0.1.0 (`login`, `sudo`, `python3-ldap3`,
  `cifs-utils`, `smbclient` and their dependencies), installed offline when missing.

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
