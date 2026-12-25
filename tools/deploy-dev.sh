#!/usr/bin/env bash
# Pose le code du dépôt (contrôleur, interface, plugin construit, moteur) sur une appliance kastel de test par SSH
# (clé de maintenance), dans sa version courante, puis redémarre le service. Usage : tools/deploy-dev.sh <adresse>
set -euo pipefail
A="${1:?adresse de l appliance attendue}"
R="$(cd "$(dirname "$0")/.." && pwd)"
SSH="ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new ${KASTEL_SSH_OPTS:-} root@$A"
D="$($SSH readlink -f /opt/kastel/courant)"
# jamais pendant une session (sauvegarde, restauration, test) : le redémarrage du service l'interromprait
N="$($SSH "sqlite3 /var/lib/kastel/kastel.db \"SELECT COUNT(*) FROM session WHERE state IN ('en cours','en attente')\"")"
if [ "$N" != 0 ] && [ "${KASTEL_FORCE:-0}" != 1 ]; then
  echo "refusé : $N session(s) en cours sur $A (KASTEL_FORCE=1 pour passer outre)" >&2; exit 3
fi
tar -C "$R/server" --exclude=__pycache__ --exclude=VERSION -cf - kastel | $SSH "tar -C '$D' -xf - && chown -R root:root '$D/kastel'"
$SSH "cat > '$D/kastel/LICENSE'" < "$R/LICENSE"   # texte de la licence servi en /LICENSE
if [ -x "$R/engine/target/release/kastel" ]; then
  $SSH "cat > /usr/bin/kastel.part && chmod 755 /usr/bin/kastel.part && mv /usr/bin/kastel.part /usr/bin/kastel" < "$R/engine/target/release/kastel"
fi
$SSH 'systemctl restart kastel.service; for i in $(seq 1 60); do curl -sk -m 3 https://127.0.0.1/health && exit 0; sleep 1; done; systemctl status kastel --no-pager | tail -5; exit 1'
echo
