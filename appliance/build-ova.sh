#!/usr/bin/env bash
# Construit l'OVA de l'appliance kastel et le fichier de mise à jour .kastel.
#
# Système : Debian 13 « trixie » par mmdebstrap en mode unshare (sans root), noyau linux-image-amd64, open-vm-tools,
# Python 3 et les paquets Debian du contrôleur (fastapi, uvicorn, pyvmomi, cryptography, httpx, jwt, qrcode), login
# (/bin/login, plus « Essential » en Debian 13 : sans lui la console refuse toute connexion), sudo
# (compte console kastel-ops, droit limité à /usr/sbin/kastel-ctl),
# outils de montage des points (fuse3, ntfs-3g, xfsprogs, e2fsprogs, dmsetup), client NFS, nftables,
# systemd-networkd ; moteur Rust « kastel » (engine/, compilé en release) dans /usr/bin. Disque GPT : ESP (GRUB EFI
# autonome) + racine ext4 remplie par « mke2fs -d » ; image convertie en VMDK streamOptimized ; OVF avec propriétés.
#
# Usage : appliance/build-ova.sh <version>           → dist/kastel-<v>.ova, dist/kastel-<v>.kastel, SHA256SUMS
#         KASTEL_SEUL=1 appliance/build-ova.sh <v>    → fichier de mise à jour .kastel seul
# Le fichier .kastel embarque (kastel/deps) les paquets .deb de l'image absents de l'image 0.1.0 ou dans une autre
# version (appliance/paquets-0.1.0.txt, « nom version » relevés dans l'OVA 0.1.0) : une appliance plus ancienne les
# installe hors ligne à la mise à jour (server/kastel/dependances.py).
# Paquets hôtes : mmdebstrap uidmap e2fsprogs fdisk mtools grub-efi-amd64-bin qemu-utils, cargo, Node.js (plugin)
set -euo pipefail
umask 022
export PATH="$PATH:/usr/sbin:/sbin:$HOME/.cargo/bin"
V="${1:?version attendue (ex. 0.1.0)}"
[[ "$V" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "version x.y.z attendue" >&2; exit 2; }
ICI="$(cd "$(dirname "$0")" && pwd)"
RACINE="$(cd "$ICI/.." && pwd)"
DIST="$RACINE/dist"
W="${KASTEL_BUILD_DIR:-/var/tmp/kastel-build}/$V"
DISQUE_GIO=20
ESP_MIO=128
mkdir -p "$DIST" "$W"
chmod 755 "$(dirname "$W")" "$W"
rm -rf "$W/stage" "$W"/*.img "$W"/*.vmdk "$W"/ova
mkdir -p "$W/stage" "$W/ova"

echo "== moteur (Rust)"
# chemins de la machine de construction retirés du binaire (emplacements des messages de panique)
RUSTFLAGS="${RUSTFLAGS:-} --remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=/cargo --remap-path-prefix=$RACINE=/kastel" \
  bash -c 'cd "$1/engine" && cargo build --release -j"$(nproc)" >/dev/null' _ "$RACINE"
install -m 755 "$RACINE/engine/target/release/kastel" "$W/stage/kastel-bin"

if [ "${KASTEL_SANS_PLUGIN:-0}" != 1 ] && [ -d "$RACINE/plugin" ] && [ -f "$RACINE/plugin/package.json" ]; then
  echo "== plugin du vSphere Client (Angular / Clarity)"
  ( cd "$RACINE/plugin" && { [ -d node_modules ] || npm ci --no-audit --no-fund >/dev/null; } \
      && python3 "$RACINE/tools/plugin-i18n.py" >/dev/null && node node_modules/@angular/cli/bin/ng.js build >/dev/null )
  [ -f "$RACINE/server/kastel/static/plugin/index.html" ] || { echo "plugin non construit" >&2; exit 1; }
fi

echo "== paquet du contrôleur"
cp -r "$RACINE/server/kastel" "$W/stage/kastel"
find "$W/stage" -name __pycache__ -prune -exec rm -rf {} +
chmod -R u=rwX,go=rX "$W/stage"
echo "$V" > "$W/stage/kastel/VERSION"
install -m 644 "$RACINE/LICENSE" "$W/stage/kastel/LICENSE"   # servi en /LICENSE (AGPL)
# script d'installation des mises à jour : posé par l'OVA et par kastel.dependances après une mise à jour
mkdir -p "$W/stage/kastel/systeme"
install -m 755 "$ICI/kastel-maj" "$W/stage/kastel/systeme/kastel-maj"
cp "$W/stage/kastel-bin" "$W/stage/kastel/kastel-engine"

echo "== système (mmdebstrap)"
ROOTUUID="$(cat /proc/sys/kernel/random/uuid)"
PAQUETS=linux-image-amd64,systemd-sysv,systemd-resolved,udev,dbus,open-vm-tools,python3-fastapi,python3-uvicorn,\
python3-pyvmomi,python3-cryptography,python3-httpx,python3-jwt,python3-qrcode,ca-certificates,\
nftables,iproute2,iputils-ping,iputils-arping,less,nano,e2fsprogs,xfsprogs,ntfs-3g,dmsetup,fuse3,nfs-common,\
util-linux,initramfs-tools,zstd,passwd,login,sudo,systemd-timesyncd,sqlite3,openssh-server,lsof,curl,python3-pydantic,python3-yaml,python3-ldap3,cifs-utils,smbclient
rm -rf "$W/debs"; mkdir -p "$W/debs"
# paquets téléchargés gardés (essential/unlink + sync-out avant « apt-get clean ») : ceux qui ne sont pas dans l'image
# 0.1.0 (ou pas dans la même version) vont dans le fichier .kastel (kastel/deps), installés hors ligne à la mise à jour
TMPDIR="$W" mmdebstrap --mode=unshare --variant=apt --components=main --include="$PAQUETS" \
  --skip=essential/unlink \
  --customize-hook="mkdir -p \"\$1/opt/kastel/versions/$V\" \"\$1/usr/lib/kastel\"" \
  --customize-hook="copy-in $W/stage/kastel /opt/kastel/versions/$V" \
  --customize-hook="upload $W/stage/kastel-bin /usr/bin/kastel" \
  --customize-hook="copy-in $ICI/kastel-maj /usr/lib/kastel" \
  --customize-hook="copy-in $ICI/systemd/kastel.service $ICI/systemd/kastel-premier.service $ICI/systemd/kastel-maj.path $ICI/systemd/kastel-maj.service /etc/systemd/system" \
  --customize-hook="copy-in $ICI/nftables.conf /etc" \
  --customize-hook="sync-out /var/cache/apt/archives $W/debs" \
  --customize-hook="chroot \"\$1\" dpkg-query -W -f '\${Package} \${Version}\\n' > \"\$1/tmp/paquets-image.txt\"" \
  --customize-hook="download /tmp/paquets-image.txt $W/paquets-image.txt" \
  --customize-hook='rm -f "$1/tmp/paquets-image.txt"' \
  --customize-hook="copy-in $ICI/configurer-systeme.sh /tmp" \
  --customize-hook="chroot \"\$1\" sh /tmp/configurer-systeme.sh $V $ROOTUUID" \
  --customize-hook='rm -f "$1/tmp/configurer-systeme.sh"' \
  trixie "$W/rootfs.tar" http://deb.debian.org/debian

echo "== fichier de mise à jour (.kastel)"
mkdir -p "$W/stage/kastel/deps"
: > "$W/stage/kastel/deps/paquets.txt"
for d in "$W"/debs/*.deb; do
  n="$(dpkg-deb -f "$d" Package)"; v="$(dpkg-deb -f "$d" Version)"
  grep -qxF "$n $v" "$W/paquets-image.txt" || continue          # téléchargé mais pas dans l'image
  grep -qxF "$n $v" "$ICI/paquets-0.1.0.txt" && continue        # déjà dans l'image 0.1.0, même version
  f="$n.deb"            # nom simple : apt-get refuse un chemin où la version encodée laisse « %3a »
  install -m 644 "$d" "$W/stage/kastel/deps/$f"
  echo "$n $v $f" >> "$W/stage/kastel/deps/paquets.txt"
done
sort -o "$W/stage/kastel/deps/paquets.txt" "$W/stage/kastel/deps/paquets.txt"
echo "paquets embarqués : $(wc -l < "$W/stage/kastel/deps/paquets.txt") ($(du -sh "$W/stage/kastel/deps" | cut -f1))"
for p in login sudo python3-ldap3 cifs-utils smbclient; do
  grep -q "^$p " "$W/stage/kastel/deps/paquets.txt" || { echo "paquet $p absent du fichier .kastel" >&2; exit 1; }
done
( cd "$W/stage" && find kastel -type f | sort | xargs sha256sum > SHA256SUMS )
PAQ="kastel-$V.kastel"
tar -C "$W/stage" --owner=0 --group=0 --sort=name -czf "$DIST/$PAQ" SHA256SUMS kastel
chmod 644 "$DIST/$PAQ"
rm -rf "$W/debs"
if [ "${KASTEL_SEUL:-0}" = 1 ]; then
  rm -f "$W/rootfs.tar"
  ( cd "$DIST" && sha256sum "$PAQ" )
  exit 0
fi

echo "== disque"
TOTAL=$((DISQUE_GIO * 1024))
ROOT_MIO=$((TOTAL - ESP_MIO - 2))
truncate -s 0 "$W/disque.img"; truncate -s "${TOTAL}M" "$W/disque.img"
sfdisk -q "$W/disque.img" <<SF
label: gpt
start=1MiB, size=${ESP_MIO}MiB, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B, name=ESP
start=$((ESP_MIO + 1))MiB, size=${ROOT_MIO}MiB, type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name=racine
SF
cat > "$W/grub.cfg" <<GC
set timeout=2
search --no-floppy --fs-uuid --set=root $ROOTUUID
menuentry "kastel $V" {
  linux /vmlinuz root=UUID=$ROOTUUID ro quiet
  initrd /initrd.img
}
GC
grub-mkstandalone -O x86_64-efi -o "$W/BOOTX64.EFI" --modules="part_gpt ext2 search linux normal" \
  "boot/grub/grub.cfg=$W/grub.cfg"
truncate -s "${ESP_MIO}M" "$W/esp.img"
mformat -i "$W/esp.img" -F -v ESP ::
mmd -i "$W/esp.img" ::/EFI ::/EFI/BOOT
mcopy -i "$W/esp.img" "$W/BOOTX64.EFI" ::/EFI/BOOT/BOOTX64.EFI
mke2fs -q -t ext4 -L kastel-racine -U "$ROOTUUID" -d "$W/rootfs.tar" "$W/racine.img" "${ROOT_MIO}M"
dd if="$W/esp.img" of="$W/disque.img" bs=1M seek=1 conv=notrunc,sparse status=none
dd if="$W/racine.img" of="$W/disque.img" bs=1M seek=$((ESP_MIO + 1)) conv=notrunc,sparse status=none
rm -f "$W/rootfs.tar" "$W/racine.img" "$W/esp.img"
VMDK="kastel-$V-disk1.vmdk"
qemu-img convert -O vmdk -o subformat=streamOptimized "$W/disque.img" "$W/ova/$VMDK"
rm -f "$W/disque.img"

echo "== OVF / OVA"
python3 "$ICI/ovf.py" --version "$V" --vmdk "$W/ova/$VMDK" --capacite $((TOTAL * 1024 * 1024)) \
  --sortie "$W/ova/kastel-$V.ovf"
( cd "$W/ova" && for f in "kastel-$V.ovf" "$VMDK"; do
    echo "SHA256($f)= $(sha256sum "$f" | cut -d' ' -f1)"; done > "kastel-$V.mf" )
OVA="kastel-$V.ova"
tar -C "$W/ova" --owner=0 --group=0 --format=ustar -cf "$DIST/$OVA" "kastel-$V.ovf" "kastel-$V.mf" "$VMDK"
rm -rf "$W/ova"
( cd "$DIST" && sha256sum "$OVA" "$PAQ" > SHA256SUMS )
chmod 644 "$DIST/$OVA" "$DIST/$PAQ" "$DIST/SHA256SUMS"
ls -l "$DIST/$OVA" "$DIST/$PAQ"
cat "$DIST/SHA256SUMS"
