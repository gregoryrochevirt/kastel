"""Restauration de fichiers depuis un point monté (mounts.py), sans restaurer la VM.

- Téléchargement : archive zip (modes et dates conservés) ou tar.gz (propriétaires numériques, modes, dates,
  attributs étendus dont les ACL POSIX et NTFS) ; lien à durée limitée.
- Vers la VM d'origine ou une autre VM, par VMware Tools (opérations invitées : envoi de fichier puis exécution),
  sans flux réseau vers la VM : Linux, archive tar extraite par un script sh (propriétaires, modes, ACL et
  attributs étendus conservés) ; Windows, archive zip extraite par PowerShell, ACL NTFS remises à l'identique
  (descripteur de sécurité binaire lu dans l'attribut system.ntfs_acl de ntfs-3g, appliqué par
  SetSecurityDescriptorBinaryForm), dates conservées.
- Modes : « garder » (le fichier restauré reçoit un suffixe daté à côté de l'actuel), « écraser », « ignorer si
  identique » (même taille et même contenu).

Les identifiants de l'invité ne sont jamais écrits en base : ils restent en mémoire le temps de la session."""
from __future__ import annotations

import base64
import io
import json
import os
import re
import secrets
import stat
import struct
import tarfile
import time
import zipfile

from pyVmomi import vim

from . import db, jobs, mounts, vsphere

_creds: dict[str, tuple[str, str]] = {}
_links: dict[str, dict] = {}
LINK_TTL = 15 * 60
MODES = ('garder', 'ecraser', 'ignorer')


# ---------------------------------------------------------------------------------------------- correspondances
def guest_roots(s: dict) -> dict[str, str]:
    """Volume → chemin dans l'invité : Linux par /etc/fstab du volume racine (UUID, LABEL, /dev/mapper), Windows :
    le volume qui porte Windows\\System32 est C:\\ ."""
    out: dict[str, str] = {}
    vols = [v for v in s['volumes'] if v['mount']]
    by_uuid = {}
    for v in vols:
        info = mounts.blkid(v['device'])
        by_uuid[info.get('UUID', '')] = v['id']
        if info.get('LABEL'):
            by_uuid['LABEL=' + info['LABEL']] = v['id']
        if v['name'].startswith('LVM '):
            vg, lv = v['name'][4:].split('/', 1)
            by_uuid[f'/dev/mapper/{vg}-{lv}'] = v['id']
            by_uuid[f'/dev/{vg}/{lv}'] = v['id']
    for v in vols:
        if os.path.isdir(os.path.join(v['mount'], 'Windows', 'System32')):
            out[v['id']] = 'C:\\'
        fstab = os.path.join(v['mount'], 'etc', 'fstab')
        if os.path.isfile(fstab):
            out[v['id']] = '/'
            for l in open(fstab, errors='replace'):
                f = l.split()
                if len(f) < 2 or f[0].startswith('#') or not f[1].startswith('/'):
                    continue
                key = f[0][5:] if f[0].startswith('UUID=') else f[0]
                if key in by_uuid:
                    out.setdefault(by_uuid[key], f[1])
                    if by_uuid[key] != v['id'] or f[1] == '/':
                        out[by_uuid[key]] = f[1]
    return out


def list_dir(mid: str, vol: str, rel: str) -> dict:
    s = mounts.get(mid)
    p = mounts.resolve(s, vol, rel)
    if not os.path.isdir(p):
        raise mounts.MountError('dossier introuvable')
    entries = []
    with os.scandir(p) as it:
        for e in it:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            entries.append({'name': e.name, 'dir': stat.S_ISDIR(st.st_mode), 'link': stat.S_ISLNK(st.st_mode),
                            'size': st.st_size, 'mtime': int(st.st_mtime), 'mode': stat.filemode(st.st_mode),
                            'uid': st.st_uid, 'gid': st.st_gid})
    entries.sort(key=lambda e: (not e['dir'], e['name'].lower()))
    return {'volume': vol, 'path': '/' + rel.strip('/'), 'entries': entries,
            'guest_root': guest_roots(s).get(vol)}


def preview(mid: str, vol: str, rel: str, limit: int = 256 * 1024) -> dict:
    s = mounts.get(mid)
    p = mounts.resolve(s, vol, rel)
    if not os.path.isfile(p):
        raise mounts.MountError('fichier introuvable')
    with open(p, 'rb') as f:
        data = f.read(limit)
    text = None
    if b'\x00' not in data[:8192]:
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            text = data.decode('latin-1')
    return {'size': os.path.getsize(p), 'text': text, 'truncated': os.path.getsize(p) > limit}


# ---------------------------------------------------------------------------------------------- archives
def _walk(root: str, rel: str):
    base = os.path.join(root, rel)
    yield rel, base
    if os.path.isdir(base) and not os.path.islink(base):
        for dp, dn, fn in os.walk(base):
            dn.sort()
            for n in sorted(dn + fn):
                full = os.path.join(dp, n)
                yield os.path.relpath(full, root), full


_libc = None


def ntfs_acl(path: str) -> bytes | None:
    """Descripteur de sécurité NTFS (attribut étendu system.ntfs_acl de ntfs-3g). ntfs-3g répond EIO, et non
    ERANGE, quand le tampon est trop petit : os.getxattr (tampon initial de 128 octets) échoue donc dès que le
    descripteur dépasse 128 octets. La taille est demandée d'abord (getxattr avec une taille nulle)."""
    global _libc
    import ctypes
    if _libc is None:
        _libc = ctypes.CDLL(None, use_errno=True)
    p, k = os.fsencode(path), b'system.ntfs_acl'
    n = _libc.lgetxattr(p, k, None, 0)
    if n <= 0:
        return None
    buf = ctypes.create_string_buffer(n)
    m = _libc.lgetxattr(p, k, buf, n)
    return buf.raw[:m] if m > 0 else None


def build_zip(s: dict, vol: str, paths: list[str], out) -> dict:
    root = mounts.resolve(s, vol, '')
    acls = {}
    n = 0
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for rel in paths:
            mounts.resolve(s, vol, rel)
            for r, full in _walk(root, rel.strip('/')):
                st = os.lstat(full)
                zi = zipfile.ZipInfo(r + ('/' if stat.S_ISDIR(st.st_mode) else ''),
                                     time.localtime(max(st.st_mtime, 315532800))[:6])
                zi.external_attr = (st.st_mode & 0xFFFF) << 16
                zi.create_system = 3
                a = ntfs_acl(full)
                if a:
                    acls[r] = base64.b64encode(a).decode()
                if stat.S_ISDIR(st.st_mode):
                    z.writestr(zi, b'')
                elif stat.S_ISREG(st.st_mode):
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    with open(full, 'rb') as f, z.open(zi, 'w', force_zip64=True) as w:
                        while True:
                            b = f.read(1 << 20)
                            if not b:
                                break
                            w.write(b)
                    n += 1
        if acls:
            z.writestr('.kastel-acl.json', json.dumps(acls))
    return {'files': n, 'acls': len(acls)}


_ACL_TAGS = {0x01: 'user', 0x02: 'user', 0x04: 'group', 0x08: 'group', 0x10: 'mask', 0x20: 'other'}


def posix_acl_text(raw: bytes) -> str:
    """xattr system.posix_acl_* (format binaire du noyau, version 2) → texte court d'ACL à identifiants numériques,
    forme lue par GNU tar --acls (en-têtes PAX SCHILY.acl.access / SCHILY.acl.default)."""
    if len(raw) < 4 or struct.unpack_from('<I', raw, 0)[0] != 2:
        raise ValueError('ACL POSIX : version inconnue')
    out = []
    for o in range(4, len(raw) - 7, 8):
        tag, perm, ident = struct.unpack_from('<HHI', raw, o)
        name = _ACL_TAGS.get(tag)
        if not name:
            raise ValueError(f'ACL POSIX : étiquette {tag:#x} inconnue')
        q = str(ident) if tag in (0x02, 0x08) else ''
        rwx = ('r' if perm & 4 else '-') + ('w' if perm & 2 else '-') + ('x' if perm & 1 else '-')
        out.append(f'{name}:{q}:{rwx}')
    return ','.join(out)


def build_tar(s: dict, vol: str, paths: list[str], out, prefix: str = '') -> dict:
    root = mounts.resolve(s, vol, '')
    n = 0
    with tarfile.open(fileobj=out, mode='w:gz', format=tarfile.PAX_FORMAT) as t:
        for rel in paths:
            mounts.resolve(s, vol, rel)
            for r, full in _walk(root, rel.strip('/')):
                ti = t.gettarinfo(full, arcname=(prefix.strip('/') + '/' + r).lstrip('/') if prefix else r)
                ti.uname = ti.gname = ''
                px = {}
                try:
                    for k in os.listxattr(full, follow_symlinks=False):
                        v = os.getxattr(full, k, follow_symlinks=False)
                        if k == 'system.posix_acl_access':
                            px['SCHILY.acl.access'] = posix_acl_text(v)
                        elif k == 'system.posix_acl_default':
                            px['SCHILY.acl.default'] = posix_acl_text(v)
                        else:
                            px['SCHILY.xattr.' + k] = v.decode('latin-1')
                except (OSError, ValueError):
                    pass
                ti.pax_headers = px
                if ti.isreg():
                    with open(full, 'rb') as f:
                        t.addfile(ti, f)
                    n += 1
                else:
                    t.addfile(ti)
    return {'files': n}


def create_link(mid: str, vol: str, paths: list[str], fmt: str, actor: str) -> str:
    if fmt not in ('zip', 'tar'):
        raise ValueError('format zip ou tar')
    s = mounts.get(mid)
    for p in paths:
        mounts.resolve(s, vol, p)
    tok = secrets.token_urlsafe(24)
    now = time.time()
    for k, v in list(_links.items()):
        if v['exp'] < now:
            _links.pop(k, None)
    _links[tok] = {'mid': mid, 'vol': vol, 'paths': paths, 'fmt': fmt, 'exp': now + LINK_TTL, 'actor': actor}
    db.audit(actor, '-', 'fichiers.telecharger', s['vm_name'],
             {'point': s['point_id'], 'volume': vol, 'chemins': paths[:50], 'format': fmt})
    return tok


def link(tok: str) -> dict:
    v = _links.get(tok)
    if not v or v['exp'] < time.time():
        raise mounts.MountError('lien expiré')
    return v


# ---------------------------------------------------------------------------------------------- vers une VM
LINUX_SCRIPT = r'''#!/bin/sh
# Restauration kastel : $1 archive, $2 mode (garder|ecraser|ignorer), $3 suffixe, $4 destination
set -u
A="$1"; MODE="$2"; SUF="$3"; DEST="$4"
T="$(mktemp -d /tmp/kastel-r.XXXXXX)"
tar -xpzf "$A" -C "$T" --numeric-owner --xattrs --xattrs-include='*' --acls 2>/dev/null || tar -xpzf "$A" -C "$T" --numeric-owner || exit 3
cd "$T" || exit 4
n=0; k=0; e=0
find . -mindepth 1 | sort | while IFS= read -r f; do
  d="$DEST/${f#./}"
  if [ -d "$f" ] && [ ! -L "$f" ]; then
    [ -d "$d" ] || { mkdir -p "$d" && cp -a --attributes-only "$f" "$d" 2>/dev/null; }
    continue
  fi
  if [ -e "$d" ] || [ -L "$d" ]; then
    case "$MODE" in
      ignorer) if cmp -s "$f" "$d"; then continue; fi; d="$d$SUF" ;;
      garder) d="$d$SUF" ;;
    esac
  fi
  mkdir -p "$(dirname "$d")"
  cp -a "$f" "$d" || exit 5
done
r=$?
cd / && rm -rf "$T" "$A"
exit $r
'''

WIN_SCRIPT = r'''param([string]$A, [string]$Mode, [string]$Suf, [string]$Dest)
$ErrorActionPreference = 'Stop'
trap { ($_ | Out-String) | Set-Content -LiteralPath ($A + '.err') -Encoding UTF8; exit 1 }
# la destination arrive sans barre finale (un « \" » final serait lu comme un guillemet échappé)
$Dest = $Dest.TrimEnd('\') + '\'
# dossier de travail sans nom court 8.3 ($env:TEMP peut valoir C:\Users\ADMINI~1\… : les chemins relatifs
# calculés depuis FullName seraient faux)
$T = Join-Path $env:SystemRoot ('Temp\kastel-r-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $T -Force | Out-Null
$T = (Get-Item -LiteralPath $T).FullName
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::ExtractToDirectory($A, $T)
$aclFile = Join-Path $T '.kastel-acl.json'
$acls = @{}
if (Test-Path $aclFile) { (Get-Content $aclFile -Raw | ConvertFrom-Json).psobject.Properties | ForEach-Object { $acls[$_.Name] = $_.Value }; Remove-Item $aclFile }
$zip = [System.IO.Compression.ZipFile]::OpenRead($A)
$dates = @{}; foreach ($e in $zip.Entries) { $dates[$e.FullName.TrimEnd('/')] = $e.LastWriteTime.DateTime }; $zip.Dispose()
$items = Get-ChildItem -LiteralPath $T -Recurse -Force | Sort-Object FullName
foreach ($i in $items) {
  $rel = $i.FullName.Substring($T.Length + 1)
  $relz = $rel -replace '\\', '/'
  $d = Join-Path $Dest $rel
  if ($i.PSIsContainer) { if (-not (Test-Path -LiteralPath $d)) { New-Item -ItemType Directory -Path $d -Force | Out-Null } }
  else {
    if (Test-Path -LiteralPath $d) {
      if ($Mode -eq 'ignorer' -and ((Get-FileHash -LiteralPath $d).Hash -eq (Get-FileHash -LiteralPath $i.FullName).Hash)) { continue }
      if ($Mode -ne 'ecraser') { $d = $d + $Suf }
    }
    $parent = Split-Path -Parent $d
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    Copy-Item -LiteralPath $i.FullName -Destination $d -Force
  }
  if ($acls.ContainsKey($relz)) {
    $acl = Get-Acl -LiteralPath $d
    $acl.SetSecurityDescriptorBinaryForm([Convert]::FromBase64String($acls[$relz]))
    Set-Acl -LiteralPath $d -AclObject $acl
  }
  if ($dates.ContainsKey($relz)) { (Get-Item -LiteralPath $d -Force).LastWriteTime = $dates[$relz] }
}
Remove-Item -LiteralPath $T -Recurse -Force
Remove-Item -LiteralPath $A -Force
'''


def submit_to_vm(mid: str, vol: str, paths: list[str], target_uuid: str | None, dest: str | None, mode: str,
                 user: str, password: str, actor: str) -> str:
    if mode not in MODES:
        raise ValueError('mode : garder, ecraser ou ignorer')
    s = mounts.get(mid)
    for p in paths:
        mounts.resolve(s, vol, p)
    # clé de l'index (résultat de recherche) ou numéro de volume : numéro de volume de la session
    vol = next(v['id'] for v in s['volumes'] if vol in (v['id'], v['key']))
    target_uuid = target_uuid or s['vm_uuid']
    vm = db.one('SELECT * FROM vm WHERE uuid=?', (target_uuid,))
    if not vm:
        raise ValueError('VM cible inconnue')
    if not dest:
        dest = guest_roots(s).get(vol)
        if not dest:
            raise ValueError('emplacement d\'origine inconnu pour ce volume : indiquer le dossier de destination')
    if not re.fullmatch(r'^(/[^\x00]*|[A-Za-z]:\\[^\x00]*)$', dest):
        raise ValueError('destination : chemin absolu Linux (/…) ou Windows (C:\\…)')
    sid = jobs.submit('fichiers', f'fichiers:{target_uuid}', vm['name'], actor,
                      {'mount': mid, 'volume': vol, 'paths': paths, 'target': target_uuid, 'dest': dest,
                       'mode': mode, 'point_id': s['point_id'], 'source_vm': s['vm_name'], 'user': user})
    _creds[sid] = (user, password)
    return sid


@jobs.register('fichiers')
def run_file_restore(ctx: jobs.Ctx) -> dict:
    p = ctx.params
    user, pw = _creds.pop(ctx.id, (None, None))
    if not pw:
        raise RuntimeError('identifiants de l\'invité absents (session relancée après un redémarrage : la refaire)')
    s = mounts.get(p['mount'])
    vmrow = db.one('SELECT * FROM vm WHERE uuid=?', (p['target'],))
    c = vsphere.open_vc(vmrow['vcenter_id'])
    try:
        vm = c.vm_by_uuid(p['target'])
        if vm.guest.toolsRunningStatus != 'guestToolsRunning':
            raise RuntimeError(f'VMware Tools ne tourne pas dans {vm.name}')
        auth = c.guest_auth(user, pw)
        windows = (vm.guest.guestFamily == 'windowsGuest') or p['dest'][1:3] == ':\\'
        suf = time.strftime('.kastel-%Y%m%d-%H%M%S')
        buf = io.BytesIO()
        if windows:
            info = build_zip(s, p['volume'], p['paths'], buf)
            tmp = f'C:\\Windows\\Temp\\kastel-{ctx.id}'
            c.guest_upload(vm, auth, tmp + '.zip', buf.getvalue())
            c.guest_upload(vm, auth, tmp + '.ps1', WIN_SCRIPT.encode('utf-8-sig'))
            ctx.log(f'{info["files"]} fichiers ({len(buf.getvalue()) >> 10} Kio, {info["acls"]} ACL NTFS) envoyés '
                    f'dans {vm.name} par VMware Tools')
            prog = 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe'
            args = (f'-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{tmp}.ps1" -A "{tmp}.zip" '
                    f'-Mode {p["mode"]} -Suf "{suf}" -Dest "{p["dest"].rstrip(chr(92))}"')
            rc = c.guest_run(vm, auth, prog, args)
            if rc != 0:
                try:
                    err = c.guest_download(vm, auth, tmp + '.zip.err').decode('utf-8-sig', 'replace').strip()
                    ctx.log(f'erreur dans l\'invité : {err[:1500]}')
                except Exception:  # noqa: BLE001 - pas de fichier d'erreur : le code retour suffit
                    pass
            try:
                c.guest_run(vm, auth, prog, f'-NoProfile -Command "Remove-Item -Force -ErrorAction SilentlyContinue '
                            f'\'{tmp}.ps1\',\'{tmp}.zip\',\'{tmp}.zip.err\'"', timeout=60)
            except vsphere.VsphereError:
                pass
        else:
            info = build_tar(s, p['volume'], p['paths'], buf)
            tmp = f'/tmp/kastel-{ctx.id}'
            c.guest_upload(vm, auth, tmp + '.tar.gz', buf.getvalue())
            c.guest_upload(vm, auth, tmp + '.sh', LINUX_SCRIPT.encode())
            ctx.log(f'{info["files"]} fichiers ({len(buf.getvalue()) >> 10} Kio) envoyés dans {vm.name} par '
                    'VMware Tools')
            rc = c.guest_run(vm, auth, '/bin/sh', f'{tmp}.sh {tmp}.tar.gz {p["mode"]} {suf} {p["dest"]}')
            try:
                c.guest_run(vm, auth, '/bin/rm', f'-f {tmp}.sh {tmp}.tar.gz', timeout=60)
            except vsphere.VsphereError:
                pass
        if rc != 0:
            raise RuntimeError(f'extraction dans l\'invité en échec (code {rc})')
        ctx.log(f'fichiers restaurés dans {vm.name} sous {p["dest"]} (mode {p["mode"]})')
    except vim.fault.InvalidGuestLogin:
        raise RuntimeError('identifiants de l\'invité refusés') from None
    finally:
        c.close()
    db.audit(ctx.session['actor'], '-', 'fichiers.restaurer', vmrow['name'],
             {'point': p['point_id'], 'source': p['source_vm'], 'volume': p['volume'], 'chemins': p['paths'][:50],
              'destination': p['dest'], 'mode': p['mode']})
    return {'files': info['files'], 'dest': p['dest'], 'mode': p['mode'], 'vm': vmrow['name']}
