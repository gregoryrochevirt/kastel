"""Épinglage du certificat autosigné de l'appliance pour les scripts Chromium (captures, essais de charge).

Avec ignore_https_errors (Playwright), chaque nouvelle connexion TLS repasse par la question « certificat invalide »
posée au navigateur ; sous des chargements parallèles, Chromium finit par abandonner une ressource
(net::ERR_TOO_MANY_RETRIES, constaté sur /static/kastel.css). Épingler la clé publique de l'appliance dans la pile
réseau (--ignore-certificate-errors-spki-list) supprime cette question : le certificat est traité comme de confiance.
"""
import base64
import hashlib
import ssl
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import serialization


def spki(url: str) -> str:
    """Empreinte SPKI (SHA-256, base64) du certificat présenté à l'adresse https donnée."""
    u = urlsplit(url)
    pem = ssl.get_server_certificate((u.hostname, u.port or 443))
    pub = x509.load_pem_x509_certificate(pem.encode()).public_key()
    der = pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(der).digest()).decode()


def chromium_args(url: str) -> list[str]:
    """Arguments de lancement de Chromium qui font confiance à la clé de l'appliance (banc de test uniquement)."""
    return ['--ignore-certificate-errors-spki-list=' + spki(url)] if url.startswith('https://') else []
