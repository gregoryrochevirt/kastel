"""Fichier de configuration de kastel (format « kastel-config », version 1).

Un seul document (YAML, ou JSON qui en est un sous-ensemble) décrit une appliance kastel entière : système (nom
d'hôte, fuseau, NTP, syslog), réseau de management (DHCP ou IP fixe) et carte de test, compte administrateur local
et autres comptes locaux (hash scrypt), OIDC, vCenter (hôte, compte, empreinte, périmètre), dépôts NFS, SLA et
leurs affectations (dossier, centre de données, étiquette ou VM, désignés par chemin ou par nom), plugin du vSphere
Client et options.

Secrets (TOTP des comptes locaux, secret du client OIDC, mots de passe des vCenter, phrases de passe des dépôts) :
jamais en clair dans le fichier. Ils sont soit absents, soit chiffrés ensemble dans la section « secrets »
(AES-256-GCM, clé dérivée de la phrase de passe par scrypt N=2^15 r=8 p=1, sel 16 octets, nonce 12 octets, données
associées « kastel-config-file-1 »), même construction que le fichier kstore-config.

Application : système → réseau → comptes → OIDC → vCenter → dépôts → SLA → affectations → plugin → options. Le
fichier ajoute et modifie ; il ne supprime jamais de vCenter, de dépôt, de SLA ni de point. Le schéma JSON publié
(docs/kastel-config.schema.json) est généré depuis ce module par tools/docs/gen-config-schema.py.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import socket
import subprocess
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import __version__, auth, config, db

FORMAT = 'kastel-config'
VERSION = 1
AAD = b'kastel-config-file-1'
KDF = 'scrypt-n15-r8-p1'
CIPHER = 'AES-256-GCM'

HOSTNAME = r'^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$'
DOMAIN = r'^[a-z0-9]([a-z0-9-]{0,62}\.)*[a-z0-9-]{1,63}$'
TZ = r'^[A-Za-z]+(?:/[A-Za-z0-9_+-]+){0,2}$'
NTP = r'^[a-z0-9]([a-z0-9.:-]{0,250})$'
USER = r'^[a-z][a-z0-9_-]{2,31}$'
SCRYPT_HASH = r'^scrypt\$15\$8\$1\$[A-Za-z0-9+/]{22}==\$[A-Za-z0-9+/]{43}=$'
B64 = r'^[A-Za-z0-9+/]+={0,2}$'
HOST = r'^[A-Za-z0-9.:-]{1,253}$'
THUMB = r'^([0-9A-F]{2}:){31}[0-9A-F]{2}$'
HTTPS_URL = r'^https://[A-Za-z0-9.:-]+(/[A-Za-z0-9._~%/-]*)?$'
PUBLIC_URL = r'^https://[A-Za-z0-9.:\[\]-]+$'
GROUPE_OIDC = r'^[A-Za-z0-9 _./-]{1,128}$'
CLAIM = r'^[A-Za-z0-9._-]{1,64}$'
REPO_NAME = r'^[a-z0-9][a-z0-9-]{0,62}$'
NFS_EXPORT = r'^/[A-Za-z0-9._/-]{0,250}$'
NFS_OPTIONS = r'^[a-z0-9=,._-]{0,200}$'
SLA_NAME = r'^[A-Za-z0-9][A-Za-z0-9 _.-]{0,62}$'
NET_NAME = r'^[A-Za-z0-9 _.()-]{1,80}$'
DC_NAME = r'^[^/\x00-\x1f]{1,80}$'
TARGET = r'^[^\x00-\x1f]{1,400}$'
TOTP = r'^[A-Z2-7]{16,64}$'

SECTIONS = ('system', 'network', 'admin', 'users', 'oidc', 'vcenters', 'repositories', 'slas', 'assignments',
            'plugin', 'options')


class M(BaseModel):
    model_config = ConfigDict(extra='forbid')


def _ip(v: str) -> str:
    try:
        return str(ipaddress.ip_address(v))
    except ValueError:
        raise ValueError('adresse IP attendue') from None


def _ipv4_iface(v: str) -> str:
    try:
        i = ipaddress.ip_interface(v)
    except ValueError:
        raise ValueError('adresse IPv4 avec préfixe attendue (ex. 192.0.2.30/24)') from None
    if i.version != 4 or '/' not in v:
        raise ValueError('adresse IPv4 avec préfixe attendue (ex. 192.0.2.30/24)')
    return i.with_prefixlen


# --------------------------------------------------------------------------------------------- système, réseau
class Syslog(M):
    host: str = Field(pattern=HOST)
    port: int = Field(default=514, ge=1, le=65535)
    protocol: Literal['udp', 'tcp'] = 'udp'


class System(M):
    hostname: str | None = Field(default=None, pattern=HOSTNAME)
    timezone: str | None = Field(default=None, pattern=TZ)
    ntp: list[str] = Field(default_factory=list, max_length=8)
    syslog: Syslog | None = None

    @field_validator('ntp')
    @classmethod
    def _n(cls, v):
        for s in v:
            if not re.fullmatch(NTP, s):
                raise ValueError(f'serveur NTP {s} invalide')
        return v


class Management(M):
    """Carte 1 de l'appliance (management : vCenter, ESXi, dépôts, interface web)."""
    mode: Literal['dhcp', 'static'] = 'dhcp'
    address: str | None = None          # IPv4/préfixe, mode static
    gateway: str | None = None
    dns: list[str] = Field(default_factory=list, max_length=4)
    domain: str | None = Field(default=None, pattern=DOMAIN, max_length=200)

    @field_validator('address')
    @classmethod
    def _a(cls, v):
        return _ipv4_iface(v) if v else v

    @field_validator('gateway')
    @classmethod
    def _g(cls, v):
        return _ip(v) if v else v

    @field_validator('dns')
    @classmethod
    def _d(cls, v):
        return [_ip(x) for x in v]

    @model_validator(mode='after')
    def _c(self):
        if self.mode == 'static' and not self.address:
            raise ValueError('mode static : address requise')
        if self.mode == 'dhcp' and (self.address or self.gateway):
            raise ValueError('mode dhcp : ni address ni gateway')
        return self


class TestNic(M):
    """Carte 2 de l'appliance, branchée sur le groupe de ports isolé des tests de restaurabilité (jamais d'adresse
    fixe : kastel y prend, le temps d'un test, l'adresse de la passerelle d'origine de la VM testée)."""
    enabled: bool = True


class Network(M):
    management: Management | None = None
    test: TestNic = Field(default_factory=TestNic)


# --------------------------------------------------------------------------------------------- comptes, annuaire
class Admin(M):
    """Premier compte administrateur local (TOTP : secrets.totp.<username> ; sinon enrôlé à la première connexion
    par son identifiant et son mot de passe, QR code)."""
    username: str = Field(default='kastel-admin', pattern=USER)
    password_hash: str = Field(pattern=SCRYPT_HASH)


class LocalUser(M):
    username: str = Field(pattern=USER)
    role: Literal['admin', 'operator', 'reader']
    password_hash: str = Field(pattern=SCRYPT_HASH)
    disabled: bool = False


class OidcRoles(M):
    admin: list[str] = Field(default_factory=list, max_length=32)
    operator: list[str] = Field(default_factory=list, max_length=32)
    reader: list[str] = Field(default_factory=list, max_length=32)

    @field_validator('admin', 'operator', 'reader')
    @classmethod
    def _g(cls, v):
        for g in v:
            if not re.fullmatch(GROUPE_OIDC, g):
                raise ValueError(f'groupe {g} invalide')
        return v


class Oidc(M):
    enabled: bool = False
    issuer: str = Field(default='', pattern=r'^(?:' + HTTPS_URL[1:-1] + r')?$')
    client_id: str = Field(default='kastel', pattern=r'^[A-Za-z0-9._-]{1,64}$')
    groups_claim: str = Field(default='groups', pattern=CLAIM)
    username_claim: str = Field(default='preferred_username', pattern=CLAIM)
    scopes: str = Field(default='openid profile email', pattern=r'^[a-z0-9_ :.-]{1,200}$')
    roles: OidcRoles = Field(default_factory=OidcRoles)
    public_url: str = Field(default='', pattern=r'^(?:' + PUBLIC_URL[1:-1] + r')?$')

    @field_validator('issuer')
    @classmethod
    def _i(cls, v):
        return v.rstrip('/')

    @model_validator(mode='after')
    def _e(self):
        if self.enabled and not self.issuer:
            raise ValueError('OIDC activé : issuer requis')
        return self


# --------------------------------------------------------------------------------------------- vCenter, dépôts, SLA
class Vcenter(M):
    """Mot de passe : secrets.vcenter_passwords.<host>."""
    host: str = Field(pattern=HOST)
    username: str = Field(min_length=1, max_length=200)
    thumbprint: str = Field(pattern=r'^([0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}$')
    scope: list[str] = Field(default_factory=list, max_length=100)

    @field_validator('thumbprint')
    @classmethod
    def _t(cls, v):
        return v.upper()

    @field_validator('scope')
    @classmethod
    def _s(cls, v):
        for d in v:
            if not re.fullmatch(DC_NAME, d):
                raise ValueError(f'centre de données {d!r} invalide')
        return v


class Repository(M):
    """Dépôt NFS (kstore ou autre serveur NFS). Phrase de passe : secrets.repository_passphrases.<name> ; absente,
    kastel en génère une à la création (à exporter aussitôt : sans elle, le dépôt est illisible)."""
    name: str = Field(pattern=REPO_NAME)
    server: str = Field(pattern=r'^[A-Za-z0-9.:-]{1,253}$')
    export: str = Field(pattern=NFS_EXPORT)
    options: str = Field(default='', pattern=NFS_OPTIONS)


class Sla(M):
    name: str = Field(pattern=SLA_NAME)
    repository: str = Field(pattern=REPO_NAME)
    frequency_hours: int = Field(default=24, ge=1, le=24 * 31)
    retention_points: int = Field(default=14, ge=1, le=10000)
    retention_days: int = Field(default=0, ge=0, le=3650)
    window_start: str | None = Field(default=None, pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    verify_every_days: int = Field(default=1, ge=0, le=365)
    test_network: str | None = Field(default=None, pattern=NET_NAME)
    quiesce: bool = True
    index_files: bool = True
    enabled: bool = True


class Assignment(M):
    """Affectation d'un SLA. target : chemin « centre/dossier/sous-dossier » (folder), nom du centre de données
    (datacenter), « catégorie/étiquette » (tag) ou nom de la VM (vm). ref : identifiant vCenter (moid ou id
    d'étiquette), utilisé si target ne se résout pas ; écrit par l'export."""
    sla: str = Field(pattern=SLA_NAME)
    vcenter: str = Field(pattern=HOST)
    kind: Literal['folder', 'datacenter', 'tag', 'vm']
    target: str = Field(pattern=TARGET)
    ref: str | None = Field(default=None, pattern=r'^[A-Za-z0-9:_.-]{1,200}$')


class Plugin(M):
    """Plugin du vSphere Client servi par l'appliance : enregistré dans vCenter (enabled: true) ou retiré."""
    enabled: bool = False
    vcenter: str | None = Field(default=None, pattern=HOST)
    public_url: str | None = Field(default=None, pattern=PUBLIC_URL)

    @model_validator(mode='after')
    def _v(self):
        if self.enabled and not self.vcenter:
            raise ValueError('plugin : vcenter requis pour l\'enregistrement')
        return self


class Options(M):
    tag_sync: bool = True       # étiquette vCenter « kastel-sla » tenue à jour sur chaque VM protégée


# --------------------------------------------------------------------------------------------- secrets
class EncryptedSecrets(M):
    kdf: Literal['scrypt-n15-r8-p1'] = KDF
    cipher: Literal['AES-256-GCM'] = CIPHER
    salt: str = Field(pattern=B64, min_length=24, max_length=24)
    nonce: str = Field(pattern=B64, min_length=16, max_length=16)
    ct: str = Field(pattern=B64, min_length=24, max_length=2_000_000)


class Secrets(M):
    """Contenu déchiffré de la section « secrets » (jamais écrit en clair dans un fichier)."""
    totp: dict[str, str] = Field(default_factory=dict)                     # compte local → secret TOTP (base32)
    oidc_client_secret: str | None = Field(default=None, min_length=1, max_length=500)
    vcenter_passwords: dict[str, str] = Field(default_factory=dict)        # hôte vCenter → mot de passe
    repository_passphrases: dict[str, str] = Field(default_factory=dict)   # nom du dépôt → phrase de passe

    @field_validator('totp')
    @classmethod
    def _t(cls, v):
        for k, s in v.items():
            if not re.fullmatch(USER, k) or not re.fullmatch(TOTP, s):
                raise ValueError(f'TOTP de {k} invalide')
        return v

    @field_validator('vcenter_passwords')
    @classmethod
    def _v(cls, v):
        for k, s in v.items():
            if not re.fullmatch(HOST, k) or not 1 <= len(s) <= 500:
                raise ValueError(f'mot de passe du vCenter {k} invalide')
        return v

    @field_validator('repository_passphrases')
    @classmethod
    def _r(cls, v):
        for k, s in v.items():
            if not re.fullmatch(REPO_NAME, k) or not 12 <= len(s) <= 1000:
                raise ValueError(f'phrase de passe du dépôt {k} : 12 caractères minimum')
        return v


class Meta(M):
    created: str | None = Field(default=None, max_length=40)
    source_host: str | None = Field(default=None, max_length=253)
    kastel_version: str | None = Field(default=None, max_length=40)
    generator: str | None = Field(default=None, max_length=80)
    comment: str | None = Field(default=None, max_length=500)


class KastelConfig(M):
    """Document complet du fichier de configuration."""
    format: Literal['kastel-config']
    version: Literal[1]
    meta: Meta | None = None
    system: System | None = None
    network: Network | None = None
    admin: Admin | None = None
    users: list[LocalUser] = Field(default_factory=list, max_length=200)
    oidc: Oidc | None = None
    vcenters: list[Vcenter] = Field(default_factory=list, max_length=32)
    repositories: list[Repository] = Field(default_factory=list, max_length=64)
    slas: list[Sla] = Field(default_factory=list, max_length=500)
    assignments: list[Assignment] = Field(default_factory=list, max_length=10000)
    plugin: Plugin | None = None
    options: Options = Field(default_factory=Options)
    secrets: EncryptedSecrets | None = None

    @model_validator(mode='after')
    def _c(self):
        def uniques(items, key, what):
            vus = set()
            for i in items:
                k = getattr(i, key)
                if k in vus:
                    raise ValueError(f'{what} {k} en double')
                vus.add(k)
            return vus
        noms = uniques(self.users, 'username', 'compte')
        if self.admin and self.admin.username in noms:
            raise ValueError(f'compte {self.admin.username} à la fois dans admin et users')
        vcs = uniques(self.vcenters, 'host', 'vCenter')
        depots = uniques(self.repositories, 'name', 'dépôt')
        slas = uniques(self.slas, 'name', 'SLA')
        known_repos = depots | set(_existing('SELECT name FROM repository'))
        for s in self.slas:
            if s.repository not in known_repos:
                raise ValueError(f'SLA {s.name} : dépôt {s.repository} inconnu')
        known_slas = slas | set(_existing('SELECT name FROM sla'))
        known_vcs = vcs | set(_existing('SELECT host FROM vcenter'))
        vus = set()
        for a in self.assignments:
            if a.sla not in known_slas:
                raise ValueError(f'affectation de {a.target} : SLA {a.sla} inconnu')
            if a.vcenter not in known_vcs:
                raise ValueError(f'affectation de {a.target} : vCenter {a.vcenter} inconnu')
            k = (a.vcenter, a.kind, a.target)
            if k in vus:
                raise ValueError(f'affectation de {a.target} en double')
            vus.add(k)
        if self.plugin and self.plugin.enabled and self.plugin.vcenter not in known_vcs:
            raise ValueError(f'plugin : vCenter {self.plugin.vcenter} inconnu')
        return self

    def complete(self, secrets: Secrets | None = None) -> list[str]:
        """Questions de l'assistant de premier démarrage encore sans réponse (vide : aucune question)."""
        manque = []
        if not self.admin:
            manque.append('admin')
        elif not (secrets and secrets.totp.get(self.admin.username)):
            manque.append('admin_totp')
        return manque


_VALIDATION_DB = {'on': True}


def _existing(sql: str) -> list[str]:
    """Objets déjà en base (un SLA du fichier peut viser un dépôt existant) ; ignoré hors appliance."""
    if not _VALIDATION_DB['on'] or not os.path.exists(config.DB):
        return []
    try:
        return [next(iter(r.values())) for r in db.q(sql)]
    except Exception:  # noqa: BLE001 - base absente ou non initialisée : validation du fichier seul
        return []


# --------------------------------------------------------------------------------------------- lecture / écriture
class ConfigError(ValueError):
    pass


def _sans_double(paires):
    d = {}
    for k, v in paires:
        if k in d:
            raise ConfigError(f'clé en double : {k}')
        d[k] = v
    return d


def _yaml_loader():
    """SafeLoader qui refuse les clés en double (PyYAML garderait sinon la dernière sans rien dire)."""
    import yaml

    class Loader(yaml.SafeLoader):
        pass

    def mapping(loader, node, deep=False):
        loader.flatten_mapping(node)
        vus = set()
        for k, _v in node.value:
            cle = loader.construct_object(k, deep=deep)
            if cle in vus:
                raise ConfigError(f'clé en double : {cle} (ligne {k.start_mark.line + 1})')
            vus.add(cle)
        return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)
    Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    return Loader


def parse_text(text: str) -> dict:
    """YAML (ou JSON) → dictionnaire. Refuse les étiquettes YAML, les clés en double, plus de 4 Mio. Accepte aussi le
    texte encodé en base64 (propriété guestinfo.kastel.config posée par un outil qui ne passe pas les retours à la
    ligne)."""
    if len(text) > 4 << 20:
        raise ConfigError('fichier trop gros (4 Mio au plus)')
    t = text.lstrip('\ufeff').strip()
    if t and re.fullmatch(r'[A-Za-z0-9+/=\s]+', t) and 'format' not in t:
        try:
            t = base64.b64decode(t, validate=False).decode()
        except (ValueError, UnicodeDecodeError):
            raise ConfigError('fichier illisible (ni YAML, ni JSON, ni base64)') from None
    try:
        if t.lstrip().startswith('{'):
            d = json.loads(t, object_pairs_hook=_sans_double)
        else:
            import yaml
            d = yaml.load(t, Loader=_yaml_loader())   # noqa: S506 - SafeLoader dérivé
    except ConfigError as e:
        raise ConfigError(f'fichier illisible : {e}') from None
    except Exception as e:  # noqa: BLE001 - toute erreur de syntaxe est rendue telle quelle
        raise ConfigError(f'fichier illisible : {e}') from None
    if not isinstance(d, dict):
        raise ConfigError('document YAML/JSON (dictionnaire) attendu')
    return d


def errors_text(e) -> str:
    return '; '.join(f"{'.'.join(str(x) for x in er['loc'])} : {er['msg'].removeprefix('Value error, ')}"
                     for er in e.errors()[:12])


def load(text: str) -> KastelConfig:
    return validate(parse_text(text))


def validate(d: dict) -> KastelConfig:
    from pydantic import ValidationError
    if d.get('format') != FORMAT:
        raise ConfigError('fichier de configuration kastel non reconnu (format: kastel-config attendu)')
    if d.get('version') != VERSION:
        raise ConfigError(f'version {d.get("version")} du format non prise en charge (1 attendu)')
    try:
        return KastelConfig.model_validate(d)
    except ValidationError as e:
        raise ConfigError(errors_text(e)) from None


def to_dict(cfg: KastelConfig) -> dict:
    d = cfg.model_dump(mode='json', exclude_none=True)
    for k in ('users', 'vcenters', 'repositories', 'slas', 'assignments'):
        if not d.get(k):
            d.pop(k, None)
    return d


def dump_yaml(cfg: KastelConfig | dict) -> str:
    import yaml
    d = to_dict(cfg) if isinstance(cfg, KastelConfig) else cfg
    entete = ('# Fichier de configuration kastel (format kastel-config, version 1).\n'
              '# Schéma : docs/kastel-config.schema.json\n'
              '# Aucun secret en clair : section « secrets » chiffrée par phrase de passe (ou absente).\n')
    return entete + yaml.safe_dump(d, sort_keys=False, allow_unicode=True, default_flow_style=False, width=120)


# --------------------------------------------------------------------------------------------- chiffrement
def _key(passphrase: str, salt: bytes) -> bytes:
    return hashlib.scrypt(passphrase.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 << 20, dklen=32)


def encrypt_secrets(sec: Secrets, passphrase: str, salt: bytes | None = None,
                    nonce: bytes | None = None) -> EncryptedSecrets:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if len(passphrase) < 12:
        raise ConfigError('phrase de passe : 12 caractères minimum')
    salt = salt or os.urandom(16)
    nonce = nonce or os.urandom(12)
    raw = json.dumps(sec.model_dump(mode='json', exclude_none=True), separators=(',', ':')).encode()
    ct = AESGCM(_key(passphrase, salt)).encrypt(nonce, raw, AAD)
    return EncryptedSecrets(salt=base64.b64encode(salt).decode(), nonce=base64.b64encode(nonce).decode(),
                            ct=base64.b64encode(ct).decode())


def decrypt_secrets(enc: EncryptedSecrets | None, passphrase: str | None) -> Secrets:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from pydantic import ValidationError
    if enc is None:
        return Secrets()
    if not passphrase:
        raise ConfigError('ce fichier contient des secrets chiffrés : phrase de passe requise')
    try:
        raw = AESGCM(_key(passphrase, base64.b64decode(enc.salt))).decrypt(base64.b64decode(enc.nonce),
                                                                          base64.b64decode(enc.ct), AAD)
    except Exception:  # noqa: BLE001 - mauvaise phrase et altération donnent la même erreur
        raise ConfigError('phrase de passe incorrecte ou secrets altérés') from None
    try:
        return Secrets.model_validate(json.loads(raw))
    except (ValidationError, ValueError) as e:
        raise ConfigError(f'secrets : {e}') from None


# --------------------------------------------------------------------------------------------- état courant → fichier
NET_MGMT = '/etc/systemd/network/10-kastel.network'
NET_TEST = '/etc/systemd/network/20-kastel-test.network'
NTP_CONF = '/etc/systemd/timesyncd.conf.d/kastel.conf'


def _read(p: str) -> str:
    try:
        with open(p) as f:
            return f.read()
    except OSError:
        return ''


def current_system() -> dict:
    s = db.get_setting('config_system', None)
    if s is None:
        s = {'hostname': socket.gethostname().split('.')[0].lower()}
        tz = _read('/etc/timezone').strip()
        if tz:
            s['timezone'] = tz
        ntp = re.search(r'^NTP=(.*)$', _read(NTP_CONF), re.M)
        s['ntp'] = ntp.group(1).split() if ntp else []
    s = dict(s)
    if db.get_setting('syslog', None):
        s['syslog'] = db.get_setting('syslog')
    else:
        s.pop('syslog', None)
    return s


def current_network() -> dict | None:
    n = db.get_setting('config_network', None)
    if n is not None:
        return n
    txt = _read(NET_MGMT)
    if not txt:
        return None
    m = {'mode': 'dhcp'}
    a = re.search(r'^Address=(.+)$', txt, re.M)
    if a:
        m = {'mode': 'static', 'address': a.group(1).strip()}
        g = re.search(r'^Gateway=(.+)$', txt, re.M)
        if g:
            m['gateway'] = g.group(1).strip()
    m['dns'] = re.findall(r'^DNS=(.+)$', txt, re.M)
    d = re.search(r'^Domains=(.+)$', txt, re.M)
    if d:
        m['domain'] = d.group(1).strip()
    return {'management': m, 'test': {'enabled': bool(_read(NET_TEST))}}


def _assignment_targets(vc: dict, rows: list[dict]) -> dict[str, tuple[str, str]]:
    """id d'affectation → (kind, target) lisibles, résolus dans vCenter ; repli sur le libellé enregistré."""
    out = {r['id']: (r['kind'], r['label']) for r in rows}
    if not rows or config.SIMULATION:
        return out
    from . import vsphere
    try:
        c = vsphere.Conn(vc)
    except Exception:  # noqa: BLE001 - vCenter injoignable : libellés enregistrés et identifiants (ref)
        return out
    try:
        folders = {f['moid']: f for f in c.folders()}
        tags = {t['id']: t for t in c.tags()} if any(r['kind'] == 'tag' for r in rows) else {}
        vms = {v['moid']: v['name'] for v in c.inventory()} if any(r['kind'] == 'vm' for r in rows) else {}
        for r in rows:
            if r['kind'] == 'folder' and r['ref'] in folders:
                f = folders[r['ref']]
                out[r['id']] = ('datacenter' if f['kind'] == 'datacenter' else 'folder', f['path'])
            elif r['kind'] == 'tag' and r['ref'] in tags:
                out[r['id']] = ('tag', f'{tags[r["ref"]]["category"]}/{tags[r["ref"]]["name"]}')
            elif r['kind'] == 'vm' and r['ref'] in vms:
                out[r['id']] = ('vm', vms[r['ref']])
    finally:
        c.close()
    return out


def export_dict(passphrase: str | None = None, comment: str | None = None) -> dict:
    """État courant de l'appliance → document kastel-config (secrets omis, ou chiffrés si phrase fournie)."""
    d: dict = {'format': FORMAT, 'version': VERSION,
               'meta': {'created': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'source_host': socket.gethostname(),
                        'kastel_version': __version__, 'generator': 'kastel export'}}
    if comment:
        d['meta']['comment'] = comment[:500]
    d['system'] = current_system()
    net = current_network()
    if net:
        d['network'] = net
    users = db.q('SELECT * FROM local_user ORDER BY created, username')
    first_admin = next((u for u in users if u['role'] == 'admin' and not u['disabled']), None)
    if first_admin:
        d['admin'] = {'username': first_admin['username'], 'password_hash': first_admin['pw_hash']}
    others = [{'username': u['username'], 'role': u['role'], 'password_hash': u['pw_hash'],
               'disabled': bool(u['disabled'])} for u in users if u is not first_admin]
    if others:
        d['users'] = others
    o = auth.oidc_cfg()
    d['oidc'] = {k: o.get(k) for k in ('enabled', 'issuer', 'client_id', 'groups_claim', 'username_claim',
                                       'scopes', 'roles', 'public_url')}
    d['oidc']['roles'] = {k: list((o.get('roles') or {}).get(k, [])) for k in ('admin', 'operator', 'reader')}
    vcs = db.q('SELECT * FROM vcenter ORDER BY host')
    if vcs:
        d['vcenters'] = [{'host': v['host'], 'username': v['username'], 'thumbprint': v['thumbprint'],
                          'scope': json.loads(v['scope'] or '[]')} for v in vcs]
    rps = db.q('SELECT * FROM repository ORDER BY name')
    if rps:
        d['repositories'] = [{'name': r['name'], 'server': r['server'], 'export': r['export'],
                              'options': r['options'] or ''} for r in rps]
    rname = {r['id']: r['name'] for r in rps}
    slas = db.q('SELECT * FROM sla ORDER BY name')
    if slas:
        d['slas'] = []
        for s in slas:
            e = {'name': s['name'], 'repository': rname.get(s['repository_id'], '?'),
                 'frequency_hours': s['frequency_hours'], 'retention_points': s['retention_points'],
                 'retention_days': s['retention_days'], 'verify_every_days': s['verify_every_days'],
                 'quiesce': bool(s['quiesce']), 'index_files': bool(s['index_files']), 'enabled': bool(s['enabled'])}
            if s['window_start']:
                e['window_start'] = s['window_start']
            if s['test_network']:
                e['test_network'] = s['test_network']
            d['slas'].append(e)
    sname = {s['id']: s['name'] for s in slas}
    assigns = []
    for v in vcs:
        rows = db.q('SELECT * FROM sla_assignment WHERE vcenter_id=? ORDER BY kind, label', (v['id'],))
        tg = _assignment_targets(v, rows)
        for r in rows:
            kind, target = tg[r['id']]
            assigns.append({'sla': sname.get(r['sla_id'], '?'), 'vcenter': v['host'], 'kind': kind,
                            'target': target, 'ref': r['ref']})
    if assigns:
        d['assignments'] = assigns
    p = db.get_setting('plugin', None)
    if p:
        d['plugin'] = {k: v for k, v in p.items() if k in ('enabled', 'vcenter', 'public_url') and v is not None}
    d['options'] = {'tag_sync': bool(db.get_setting('tag_sync', True))}
    if passphrase:
        sec = Secrets(
            totp={u['username']: t for u in users if (t := db.read_secret(f'totp-{u["username"]}'))},
            oidc_client_secret=db.read_secret('oidc-client-secret'),
            vcenter_passwords={v['host']: pw for v in vcs if (pw := db.read_secret(f'vcenter-{v["id"]}'))},
            repository_passphrases={r['name']: pw for r in rps if (pw := db.read_secret(f'repo-{r["id"]}'))})
        d['secrets'] = encrypt_secrets(sec, passphrase).model_dump(mode='json')
    validate(d)
    return d


# --------------------------------------------------------------------------------------------- différences
_KEYS = {'users': 'username', 'vcenters': 'host', 'repositories': 'name', 'slas': 'name'}


def _keyed(d: dict) -> dict:
    """Listes d'objets nommés → dictionnaires (différences lisibles par nom, pas par position)."""
    out = {k: v for k, v in d.items() if k not in ('meta', 'secrets', 'format', 'version')}
    for k, key in _KEYS.items():
        if k in out:
            out[k] = {i[key]: {x: y for x, y in i.items() if x != key} for i in out[k]}
    if 'assignments' in out:
        out['assignments'] = {f'{a["vcenter"]} {a["kind"]} {a["target"]}': a['sla'] for a in out['assignments']}
    return out


def diff(avant, apres, chemin: str = '') -> list[dict]:
    out = []
    if isinstance(avant, dict) and isinstance(apres, dict):
        for k in list(avant) + [k for k in apres if k not in avant]:
            p = f'{chemin}.{k}' if chemin else str(k)
            if k not in apres:
                out.append({'path': p, 'before': avant[k], 'after': None})
            elif k not in avant:
                out.append({'path': p, 'before': None, 'after': apres[k]})
            else:
                out += diff(avant[k], apres[k], p)
    elif avant != apres:
        out.append({'path': chemin, 'before': avant, 'after': apres})
    return out


def preview(cfg: KastelConfig, current: dict | None = None) -> list[dict]:
    """Ce que l'application changerait : seules les sections présentes dans le fichier sont comparées, et un objet
    absent du fichier n'est jamais supprimé (il n'apparaît donc pas comme retiré)."""
    cur = _keyed(current if current is not None else export_dict())
    new = _keyed(to_dict(cfg))
    out = []
    for sec in SECTIONS:
        if sec not in new:
            continue
        a, b = cur.get(sec), new[sec]
        if isinstance(a, dict) and isinstance(b, dict) and sec in (*_KEYS, 'assignments'):
            a = {k: v for k, v in a.items() if k in b}
        out += diff(a, b, sec) if a is not None else [{'path': sec, 'before': None, 'after': b}]
    for d in out:
        if d['path'].endswith('password_hash'):
            d['before'] = '(hash)' if d['before'] else None
            d['after'] = '(hash)' if d['after'] else None
    return out


# --------------------------------------------------------------------------------------------- application
def _run(cmd: list[str]) -> None:
    if config.SIMULATION:
        return
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise ConfigError(f'{" ".join(cmd)} : {r.stderr.strip() or r.returncode}')


def apply_system(s: System, actor: str, log: list) -> None:
    cur = db.get_setting('config_system', None) or {}
    if s.hostname and s.hostname != socket.gethostname().split('.')[0]:
        _run(['hostnamectl', 'set-hostname', s.hostname])
        log.append(f'nom d\'hôte : {s.hostname}')
    if s.timezone and s.timezone != cur.get('timezone'):
        _run(['timedatectl', 'set-timezone', s.timezone])
        log.append(f'fuseau : {s.timezone}')
    if s.ntp != cur.get('ntp', []):
        if not config.SIMULATION:
            os.makedirs(os.path.dirname(NTP_CONF), exist_ok=True)
            with open(NTP_CONF, 'w') as f:
                f.write('[Time]\nNTP=' + ' '.join(s.ntp) + '\n')
        _run(['systemctl', 'restart', 'systemd-timesyncd.service'])
        log.append('NTP : ' + (', '.join(s.ntp) or 'aucun'))
    db.set_setting('syslog', s.syslog.model_dump() if s.syslog else None)
    from . import syslogout
    syslogout.invalidate()
    db.set_setting('config_system', s.model_dump(mode='json', exclude={'syslog'}))
    db.audit(actor, '-', 'config.systeme', s.hostname or '-', s.model_dump(mode='json'))


def apply_network(n: Network, actor: str, log: list) -> None:
    if n.management:
        m = n.management
        props = {'kastel.ip': m.address or '', 'kastel.gateway': m.gateway or '', 'kastel.dns': ' '.join(m.dns),
                 'kastel.domain': m.domain or ''}
        cs = db.get_setting('config_system', None) or {}
        props['kastel.ntp'] = ' '.join(cs.get('ntp', []))
        if not config.SIMULATION:
            from . import premier
            premier.reseau(props)
        log.append('réseau de management : ' + (m.address or 'DHCP'))
    db.set_setting('config_network', n.model_dump(mode='json', exclude_none=True))
    db.audit(actor, '-', 'config.reseau', (n.management.address if n.management else None) or 'dhcp',
             n.model_dump(mode='json'))


def _upsert_user(username: str, role: str, pw_hash: str, disabled: bool, totp: str | None, actor: str,
                 log: list) -> None:
    row = db.one('SELECT * FROM local_user WHERE username=?', (username,))
    if row:
        if (row['role'], row['pw_hash'], bool(row['disabled'])) != (role, pw_hash, disabled):
            db.x('UPDATE local_user SET role=?, pw_hash=?, disabled=? WHERE username=?',
                 (role, pw_hash, 1 if disabled else 0, username))
            log.append(f'compte {username} modifié')
            db.audit(actor, '-', 'config.compte', username, {'role': role, 'desactive': disabled})
    else:
        db.x('INSERT INTO local_user(username, pw_hash, role, created, disabled) VALUES(?,?,?,?,?)',
             (username, pw_hash, role, int(time.time()), 1 if disabled else 0))
        log.append(f'compte {username} créé ({role})')
        db.audit(actor, '-', 'config.compte', username, {'role': role, 'cree': True})
    if totp and db.read_secret(f'totp-{username}') != totp:
        db.write_secret(f'totp-{username}', totp)
        db.audit(actor, '-', 'config.compte.totp', username)


def apply_accounts(cfg: KastelConfig, sec: Secrets, actor: str, log: list) -> None:
    from . import auth
    if cfg.admin:
        t = sec.totp.get(cfg.admin.username) or db.read_secret(f'totp-{cfg.admin.username}')
        off = not t and auth.sans_totp(cfg.admin.username)   # compte déjà sans double authentification (0.2.0)
        _upsert_user(cfg.admin.username, 'admin', cfg.admin.password_hash, not (t or off), t, actor, log)
        if t:
            auth.marquer_sans_totp(cfg.admin.username, False)
        elif not off:
            # enrôlé à la première connexion (identifiant + mot de passe, puis QR code)
            db.set_setting('pending-admin', cfg.admin.username)
            log.append(f'compte {cfg.admin.username} : TOTP absent, compte désactivé jusqu\'à l\'enrôlement')
    for u in cfg.users:
        t = sec.totp.get(u.username) or db.read_secret(f'totp-{u.username}')
        off = not t and auth.sans_totp(u.username)
        _upsert_user(u.username, u.role, u.password_hash, u.disabled or not (t or off), t, actor, log)


def apply_oidc(o: Oidc, sec: Secrets, actor: str, log: list) -> None:
    db.set_setting('oidc', o.model_dump(mode='json'))
    if sec.oidc_client_secret:
        db.write_secret('oidc-client-secret', sec.oidc_client_secret)
    db.audit(actor, '-', 'config.oidc', o.issuer or '-', {'actif': o.enabled})
    log.append('OIDC ' + ('activé' if o.enabled else 'désactivé'))


def apply_vcenter(v: Vcenter, sec: Secrets, actor: str, log: list) -> None:
    from . import vsphere
    row = db.one('SELECT * FROM vcenter WHERE host=?', (v.host,))
    pw = sec.vcenter_passwords.get(v.host)
    if row:
        if pw:
            db.write_secret(f'vcenter-{row["id"]}', pw)
        db.x('UPDATE vcenter SET username=?, thumbprint=?, scope=? WHERE id=?',
             (v.username, v.thumbprint, json.dumps(v.scope), row['id']))
        db.audit(actor, '-', 'config.vcenter', v.host, {'compte': v.username, 'perimetre': v.scope})
        log.append(f'vCenter {v.host} mis à jour')
        return
    if not pw:
        raise ConfigError(f'vCenter {v.host} : mot de passe absent des secrets')
    vid = db.new_id('v')
    db.write_secret(f'vcenter-{vid}', pw)
    vc = {'id': vid, 'host': v.host, 'username': v.username, 'thumbprint': v.thumbprint,
          'scope': json.dumps(v.scope)}
    iu = None
    if not config.SIMULATION:
        try:
            c = vsphere.Conn(vc)
            try:
                iu = c.content.about.instanceUuid
                dcs = {dc.name for dc in c.view(vsphere.vim.Datacenter)}
            finally:
                c.close()
        except Exception as e:
            db.delete_secret(f'vcenter-{vid}')
            raise ConfigError(f'vCenter {v.host} : {e}') from None
        unknown = set(v.scope) - dcs
        if unknown:
            db.delete_secret(f'vcenter-{vid}')
            raise ConfigError(f'vCenter {v.host} : centre(s) de données inconnu(s) : {", ".join(sorted(unknown))}')
    db.x('INSERT INTO vcenter(id, host, username, thumbprint, instance_uuid, scope, created) VALUES(?,?,?,?,?,?,?)',
         (vid, v.host, v.username, v.thumbprint, iu, json.dumps(v.scope), int(time.time())))
    db.audit(actor, '-', 'config.vcenter', v.host, {'compte': v.username, 'perimetre': v.scope, 'cree': True})
    log.append(f'vCenter {v.host} ajouté')


def apply_repository(r: Repository, sec: Secrets, actor: str, log: list) -> None:
    from . import repos
    row = db.one('SELECT * FROM repository WHERE name=?', (r.name,))
    if row:
        if (row['server'], row['export']) != (r.server, r.export):
            raise ConfigError(f'dépôt {r.name} : serveur ou export différent de l\'existant (renommer le dépôt)')
        if row['options'] != r.options:
            db.x('UPDATE repository SET options=? WHERE id=?', (r.options, row['id']))
            db.audit(actor, '-', 'config.depot', r.name, {'options': r.options})
            log.append(f'dépôt {r.name} : options {r.options or "par défaut"}')
        return
    res = repos.create(r.name, r.server, r.export, sec.repository_passphrases.get(r.name), r.options, actor)
    log.append(f'dépôt {r.name} ' + ('créé' if res.get('passphrase') is None else
                                      'créé (phrase de passe générée : exporter la configuration avec une phrase de '
                                      'passe pour la conserver)'))


def apply_sla(s: Sla, actor: str, log: list) -> None:
    from . import sla
    rep = db.one('SELECT id FROM repository WHERE name=?', (s.repository,))
    if not rep:
        raise ConfigError(f'SLA {s.name} : dépôt {s.repository} inconnu')
    d = s.model_dump()
    d.pop('repository')
    d['repository_id'] = rep['id']
    row = db.one('SELECT * FROM sla WHERE name=?', (s.name,))
    if row:
        cmp = {k: row[k] for k in d}
        cmp.update({k: bool(row[k]) for k in ('quiesce', 'index_files', 'enabled')})
        if cmp != d:
            sla.update(row['id'], d, actor)
            log.append(f'SLA {s.name} modifié')
    else:
        sla.create(d, actor)
        log.append(f'SLA {s.name} créé')


def resolve_target(a: Assignment, folders: list[dict], tags: list[dict], vms: list[dict]) -> tuple[str, str]:
    """(kind de la table sla_assignment, ref) d'une affectation : chemin de dossier, centre de données,
    « catégorie/étiquette » ou nom de VM. Fonction pure (testée sans vCenter)."""
    if a.kind in ('folder', 'datacenter'):
        want = a.target.strip('/')
        f = [x for x in folders if x['path'] == want and (x['kind'] == 'datacenter') == (a.kind == 'datacenter')]
        if len(f) == 1:
            return 'folder', f[0]['moid']
    elif a.kind == 'tag':
        cat, _, name = a.target.rpartition('/')
        t = [x for x in tags if x['name'] == name and (not cat or x['category'] == cat)]
        if len(t) == 1:
            return 'tag', t[0]['id']
        if len(t) > 1:
            raise ConfigError(f'étiquette {a.target} ambiguë : préciser « catégorie/étiquette »')
    else:
        v = [x for x in vms if x['name'] == a.target]
        if len(v) == 1:
            return 'vm', v[0]['moid']
        if len(v) > 1:
            raise ConfigError(f'plusieurs VM nommées {a.target}')
    if a.ref:
        return ('folder' if a.kind == 'datacenter' else a.kind), a.ref
    raise ConfigError(f'{a.kind} {a.target} introuvable dans le vCenter {a.vcenter}')


def apply_assignments(items: list[Assignment], actor: str, log: list) -> None:
    from . import sla
    by_vc: dict[str, list[Assignment]] = {}
    for a in items:
        by_vc.setdefault(a.vcenter, []).append(a)
    for host, lst in by_vc.items():
        vc = db.one('SELECT * FROM vcenter WHERE host=?', (host,))
        if config.SIMULATION:
            folders, tags, vms = [], [], []
            c = None
        else:
            from . import vsphere
            c = vsphere.Conn(vc)
        try:
            if c:
                folders = c.folders()
                tags = c.tags() if any(a.kind == 'tag' for a in lst) else []
                vms = c.inventory() if any(a.kind == 'vm' for a in lst) else []
            for a in lst:
                kind, ref = resolve_target(a, folders, tags, vms)
                s = db.one('SELECT id FROM sla WHERE name=?', (a.sla,))
                cur = db.one('SELECT sla_id FROM sla_assignment WHERE vcenter_id=? AND kind=? AND ref=?',
                             (vc['id'], kind, ref))
                if cur and cur['sla_id'] == s['id']:
                    continue
                sla.assign(s['id'], vc['id'], kind, ref, a.target, actor)
                log.append(f'SLA {a.sla} affecté à {a.kind} {a.target}')
        finally:
            if c:
                c.close()
        if not config.SIMULATION:
            sla.sync(vc)


def apply_plugin(p: Plugin, actor: str, log: list) -> None:
    """État voulu du plugin du vSphere Client ; l'enregistrement dans vCenter est fait par le module plugin."""
    old = db.get_setting('plugin', None) or {}
    want = p.model_dump(mode='json')
    db.set_setting('plugin', {**old, **want})
    db.audit(actor, '-', 'config.plugin', p.vcenter or '-', want)
    if config.SIMULATION or bool(old.get('registered')) == p.enabled:
        return
    from . import plugin
    if p.enabled:
        vc = db.one('SELECT * FROM vcenter WHERE host=?', (p.vcenter,))
        plugin.register(vc['id'], p.public_url, actor)
        log.append(f'plugin enregistré dans {p.vcenter}')
    else:
        plugin.unregister(actor)
        log.append('plugin retiré de vCenter')


def apply(cfg: KastelConfig, passphrase: str | None, actor: str, ip: str = '-') -> dict:
    """Applique un fichier validé dans l'ordre système → réseau → comptes → OIDC → vCenter → dépôts → SLA →
    affectations → plugin → options. Arrêt à la première erreur (les étapes déjà faites restent faites, et
    figurent dans le journal d'audit et dans la réponse)."""
    sec = decrypt_secrets(cfg.secrets, passphrase)
    log: list[str] = []
    db.audit(actor, ip, 'config.appliquer.debut', (cfg.meta.source_host if cfg.meta else None) or '-',
             {'sections': [s for s in SECTIONS if getattr(cfg, s, None)]})
    try:
        if cfg.system:
            apply_system(cfg.system, actor, log)
        if cfg.network:
            apply_network(cfg.network, actor, log)
        apply_accounts(cfg, sec, actor, log)
        if cfg.oidc:
            apply_oidc(cfg.oidc, sec, actor, log)
        for v in cfg.vcenters:
            apply_vcenter(v, sec, actor, log)
        for r in cfg.repositories:
            apply_repository(r, sec, actor, log)
        for s in cfg.slas:
            apply_sla(s, actor, log)
        if cfg.assignments:
            apply_assignments(cfg.assignments, actor, log)
        if cfg.plugin:
            apply_plugin(cfg.plugin, actor, log)
        if bool(db.get_setting('tag_sync', True)) != cfg.options.tag_sync:
            db.set_setting('tag_sync', cfg.options.tag_sync)
            log.append('synchronisation des étiquettes ' + ('activée' if cfg.options.tag_sync else 'désactivée'))
    except Exception as e:
        db.audit(actor, ip, 'config.appliquer', '-', {'fait': log, 'erreur': str(e)}, result='échec')
        raise ConfigError(f'{e} (déjà appliqué : {"; ".join(log) or "rien"})') from None
    db.audit(actor, ip, 'config.appliquer', '-', {'fait': log})
    return {'applied': log}


def firstboot(text: str, passphrase: str | None) -> dict:
    """Premier démarrage (premier.py) : fichier complet (admin + TOTP dans les secrets) → tout est appliqué, le code
    d'enrôlement est supprimé, aucune question. Fichier incomplet : appliqué aussi, l'assistant reste ouvert."""
    cfg = load(text)
    sec = decrypt_secrets(cfg.secrets, passphrase)
    r = apply(cfg, passphrase, 'premier-demarrage', 'console')
    manque = cfg.complete(sec)
    if not manque and db.q("SELECT 1 FROM local_user WHERE role='admin' AND disabled=0"):
        db.delete_secret('enroll-code')
        db.audit('premier-demarrage', 'console', 'enrolement', cfg.admin.username, {'par': 'fichier'})
    r['missing'] = manque
    return r


# --------------------------------------------------------------------------------------------- schéma JSON
FORMATS = {
    'Management': {'address': 'kastel-ipv4-iface', 'gateway': 'kastel-ip', 'dns': 'kastel-ip'},
}
ITEMS = {
    'System': {'ntp': NTP},
    'Vcenter': {'scope': DC_NAME},
    'OidcRoles': {k: GROUPE_OIDC for k in ('admin', 'operator', 'reader')},
}


def _branche(s: dict) -> list[dict]:
    if 'anyOf' in s:
        return [b for x in s['anyOf'] if x.get('type') != 'null' for b in _branche(x)]
    if s.get('type') == 'array':
        return _branche(s['items']) if 'items' in s else []
    return [s] if s.get('type') == 'string' else []


def json_schema() -> dict:
    _VALIDATION_DB['on'] = False
    try:
        s = KastelConfig.model_json_schema()
    finally:
        _VALIDATION_DB['on'] = True
    defs = s.get('$defs', {})
    for table, motif_ou_format in ((FORMATS, 'format'), (ITEMS, 'pattern')):
        for nom, champs in table.items():
            for champ, val in champs.items():
                prop = defs.get(nom, {}).get('properties', {}).get(champ)
                assert prop is not None, f'{nom}.{champ} absent du schéma'
                for b in _branche(prop):
                    b[motif_ou_format] = val
    s['$schema'] = 'https://json-schema.org/draft/2020-12/schema'
    s['$id'] = 'https://github.com/gregoryrochevirt/kastel/blob/main/docs/kastel-config.schema.json'
    s['title'] = 'kastel-config'
    s['description'] = ('Fichier de configuration kastel (version 1). Règles de champ : motifs et « format » '
                        'kastel-* ; règles de cohérence (doublons, références entre sections) : '
                        'server/kastel/configfile.py.')
    return s


# --------------------------------------------------------------------------------------------- API
router = APIRouter(prefix='/api/v1/config', tags=['configuration'])
ADMIN = Depends(auth.need('admin'))


class ExportIn(BaseModel):
    passphrase: str | None = Field(default=None, min_length=12, max_length=500)
    comment: str | None = Field(default=None, max_length=500)
    format: Literal['yaml', 'json'] = 'yaml'


class FileIn(BaseModel):
    text: str = Field(min_length=1, max_length=4 << 20)
    passphrase: str | None = Field(default=None, max_length=500)


class ApplyIn(FileIn):
    totp: str | None = Field(default=None, max_length=10)


def _http(e: Exception):
    raise HTTPException(400, str(e))


@router.get('/export')
def api_export(format: Literal['yaml', 'json'] = 'yaml', u: auth.User = ADMIN):
    """Export sans secrets (GET). Pour inclure les secrets chiffrés : POST /api/v1/config/export avec une phrase."""
    from fastapi.responses import Response
    d = export_dict()
    db.audit(u.name, '-', 'config.exporter', '-', {'secrets': False})
    return _file_response(d, format, Response)


@router.post('/export')
def api_export_secrets(b: ExportIn, u: auth.User = ADMIN):
    from fastapi.responses import Response
    try:
        d = export_dict(b.passphrase, b.comment)
    except ConfigError as e:
        _http(e)
    db.audit(u.name, '-', 'config.exporter', '-', {'secrets': bool(b.passphrase)})
    return _file_response(d, b.format, Response)


def _file_response(d: dict, fmt: str, Response):
    name = f'kastel-config-{socket.gethostname()}-{time.strftime("%Y%m%d-%H%M")}'
    if fmt == 'json':
        return Response(json.dumps(d, ensure_ascii=False, indent=2) + '\n', media_type='application/json',
                        headers={'Content-Disposition': f'attachment; filename="{name}.json"'})
    return Response(dump_yaml(d), media_type='application/yaml',
                    headers={'Content-Disposition': f'attachment; filename="{name}.yaml"'})


@router.post('/diff')
def api_diff(b: FileIn, _: auth.User = ADMIN):
    try:
        cfg = load(b.text)
        sec = decrypt_secrets(cfg.secrets, b.passphrase) if b.passphrase or cfg.secrets else Secrets()
    except ConfigError as e:
        _http(e)
    return {'changes': preview(cfg), 'secrets': {'totp': sorted(sec.totp), 'oidc': bool(sec.oidc_client_secret),
                                                 'vcenters': sorted(sec.vcenter_passwords),
                                                 'repositories': sorted(sec.repository_passphrases)}}


@router.post('/apply')
def api_apply(b: ApplyIn, request: Request, u: auth.User = ADMIN):
    auth.require_reauth(u, b.totp)
    try:
        cfg = load(b.text)
        return apply(cfg, b.passphrase, u.name, request.client.host if request.client else '-')
    except ConfigError as e:
        _http(e)


@router.get('/schema')
def api_schema(_: auth.User = ADMIN):
    return json_schema()
