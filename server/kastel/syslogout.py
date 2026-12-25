"""Envoi du journal d'audit vers un collecteur syslog externe (RFC 5424, UDP ou TCP), réglable dans l'interface."""
from __future__ import annotations

import json
import socket
import time

_cache: dict = {'t': 0, 'cfg': None}


def _cfg():
    if time.time() - _cache['t'] > 30:
        from . import db
        _cache['cfg'] = db.get_setting('syslog', None)
        _cache['t'] = time.time()
    return _cache['cfg']


def invalidate():
    _cache['t'] = 0


def send_audit(ts, actor, ip, action, target, details, result, h):
    cfg = _cfg()
    if not cfg or not cfg.get('host'):
        return
    msg = json.dumps({'actor': actor, 'ip': ip, 'action': action, 'target': target, 'details': json.loads(details),
                      'result': result, 'hash': h}, ensure_ascii=False)
    stamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(ts))
    line = f'<110>1 {stamp} {socket.gethostname()} kastel - audit - {msg}'.encode()
    try:
        if cfg.get('protocol', 'udp') == 'tcp':
            with socket.create_connection((cfg['host'], int(cfg.get('port', 514))), timeout=3) as s:
                s.sendall(f'{len(line)} '.encode() + line)
        else:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.sendto(line, (cfg['host'], int(cfg.get('port', 514))))
    except OSError:
        pass
