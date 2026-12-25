"""Test de restaurabilité d'un point (« RPO prouvé ») : la VM est restaurée sous un nom de test sur l'hôte de
l'appliance, cartes branchées sur le groupe de ports isolé (sans uplink) où se trouve la seconde carte de
l'appliance, démarrée ; on attend VMware Tools (battement de cœur vert), puis on la joint par ping :

- adresse IPv4 rapportée par VMware Tools : l'appliance prend l'adresse de la passerelle d'origine de la VM sur sa
  carte de test (comme le proxy d'un laboratoire virtuel), puis ping IPv4 ;
- sinon, adresse IPv6 locale au lien (fe80::) rapportée par VMware Tools : ping IPv6 sur la carte de test.

La VM de test est ensuite arrêtée et supprimée. Le point passe à « vérifié » avec la preuve (durées, adresse, temps
de réponse), ou « échec du test »."""
from __future__ import annotations

import ipaddress
import json
import re
import subprocess
import time

from pyVmomi import vim, vmodl

from . import config, db, hotadd, jobs, restore, vsphere

TOOLS_TIMEOUT = 15 * 60
PING_TIMEOUT = 120


def _ip(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(['ip'] + cmd, capture_output=True, text=True, timeout=20)


def guest_addresses(vm) -> dict:
    v4, v6, gw = [], [], None
    for n in vm.guest.net or []:
        for a in (n.ipConfig.ipAddress if n.ipConfig else []) or []:
            ip = ipaddress.ip_address(a.ipAddress)
            if ip.version == 4 and not ip.is_link_local:
                v4.append(f'{a.ipAddress}/{a.prefixLength}')
            elif ip.version == 6 and ip.is_link_local:
                v6.append(a.ipAddress)
    for st in vm.guest.ipStack or []:
        for r in (st.ipRouteConfig.ipRoute if st.ipRouteConfig else []) or []:
            if r.network == '0.0.0.0' and r.prefixLength == 0 and r.gateway and r.gateway.ipAddress:
                gw = r.gateway.ipAddress
    return {'ipv4': v4, 'ipv6_ll': v6, 'gateway': gw}


def ping(addr: str, v6: bool, iface: str) -> dict:
    cmd = ['ping', '-6' if v6 else '-4', '-c', '3', '-W', '2', '-I', iface, addr]
    t0 = time.time()
    while time.time() - t0 < PING_TIMEOUT:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            m = re.search(r'= [\d.]+/([\d.]+)/', r.stdout)
            return {'ok': True, 'address': addr, 'rtt_ms': float(m.group(1)) if m else None,
                    'output': r.stdout.strip().splitlines()[-1]}
        time.sleep(3)
    return {'ok': False, 'address': addr, 'output': (r.stdout + r.stderr).strip()[-300:]}


@jobs.register('test')
def run_test(ctx: jobs.Ctx) -> dict:
    point = db.one('SELECT * FROM point WHERE id=? AND forgotten IS NULL', (ctx.params['point_id'],))
    if not point:
        raise RuntimeError('point inconnu')
    sla = db.one('SELECT * FROM sla WHERE id=?', (point['sla_id'],)) or {}
    vmrow = db.one('SELECT * FROM vm WHERE uuid=?', (point['vm_uuid'],))
    c = vsphere.open_vc(vmrow['vcenter_id'] if vmrow else None)
    try:
        appliance = hotadd.self_vm(c)
        host = appliance.runtime.host
        nics = [d for d in appliance.config.hardware.device if isinstance(d, vim.vm.device.VirtualEthernetCard)]
        if len(nics) < 2:
            raise RuntimeError('l\'appliance n\'a pas de seconde carte (réseau de test isolé)')
        test_net = ctx.params.get('network') or sla.get('test_network') or getattr(nics[1].backing, 'deviceName', '')
        pg = c.find_network(host, test_net)
        if isinstance(pg, vim.Network) and not isinstance(pg, vim.dvs.DistributedVirtualPortgroup):
            sw = next((p for p in host.config.network.portgroup if p.spec.name == test_net), None)
            vs = next((s for s in host.config.network.vswitch if sw and s.name == sw.spec.vswitchName), None)
            if vs and vs.pnic:
                raise RuntimeError(f'le groupe de ports {test_net} a un uplink : test refusé (réseau non isolé)')
        elif isinstance(pg, vim.dvs.DistributedVirtualPortgroup):
            order = pg.config.defaultPortConfig.uplinkTeamingPolicy.uplinkPortOrder
            if (order.activeUplinkPort or []) or (order.standbyUplinkPort or []):
                raise RuntimeError(f'le groupe de ports distribué {test_net} a des uplinks actifs ou de secours : '
                                   'test refusé (réseau non isolé)')
        ds_name = ctx.params.get('datastore') or (json.loads(point['manifest'])['vm'].get('datastore'))
        if not any(d.name == ds_name for d in host.datastore):
            ds_name = max(host.datastore, key=lambda d: d.summary.freeSpace).name
        host_name = host.name
    finally:
        c.close()
    name = f'{point["vm_name"]}-kastel-test-{point["id"]}'[:80]
    detail = {'host': host_name, 'network': test_net, 'datastore': ds_name, 'vm': name, 'started': int(time.time())}
    t0 = time.time()
    db.x("UPDATE point SET verified='test en cours', verify_session=? WHERE id=?", (ctx.id, point['id']))
    created = None
    added_addr = None
    try:
        created = restore.restore_vm(ctx, point, name, host_name, ds_name, test_net, power_on=True)
        detail['restore_s'] = round(time.time() - t0, 1)
        ctx.log(f'VM de test démarrée après {detail["restore_s"]} s de restauration')
        c = vsphere.open_vc(vmrow['vcenter_id'] if vmrow else None)
        try:
            vm = c.by_moid(vim.VirtualMachine, created['moid'])
            t1 = time.time()
            while True:
                ctx.check()
                if vm.guest.toolsRunningStatus == 'guestToolsRunning' and vm.guestHeartbeatStatus == 'green':
                    break
                if time.time() - t1 > TOOLS_TIMEOUT:
                    raise RuntimeError('VMware Tools ne répond pas après 15 min (démarrage de l\'OS à vérifier)')
                time.sleep(5)
            detail['tools_s'] = round(time.time() - t1, 1)
            ctx.log(f'VMware Tools en marche (battement vert) après {detail["tools_s"]} s')
            addrs = {}
            t2 = time.time()
            while time.time() - t2 < 180:
                addrs = guest_addresses(vm)
                if addrs['ipv4'] or addrs['ipv6_ll']:
                    break
                time.sleep(5)
            detail['addresses'] = addrs
            iface = config.LAB_IFACE
            _ip(['link', 'set', iface, 'up'])
            if addrs['ipv4']:
                target = ipaddress.ip_interface(addrs['ipv4'][0])
                gw = addrs['gateway']
                if not gw or ipaddress.ip_address(gw) not in target.network or gw == str(target.ip):
                    hosts = [h for h in target.network.hosts() if h != target.ip]
                    gw = str(hosts[-1])
                added_addr = f'{gw}/{target.network.prefixlen}'
                r = _ip(['addr', 'add', added_addr, 'dev', iface])
                if r.returncode != 0 and 'File exists' not in r.stderr:
                    raise RuntimeError(f'adresse de test {added_addr} refusée : {r.stderr.strip()}')
                ctx.log(f'carte de test {iface} : {added_addr} (passerelle d\'origine de la VM)')
                res = ping(str(target.ip), False, iface)
            elif addrs['ipv6_ll']:
                res = ping(addrs['ipv6_ll'][0], True, iface)
            else:
                raise RuntimeError('VMware Tools ne rapporte aucune adresse IP : réseau de l\'invité non démarré')
            detail['ping'] = res
            if not res['ok']:
                raise RuntimeError(f'ping de {res["address"]} sans réponse sur le réseau isolé')
            ctx.log(f'ping de {res["address"]} : réponse en {res["rtt_ms"]} ms')
        finally:
            c.close()
        detail['ok'] = True
        detail['total_s'] = round(time.time() - t0, 1)
        db.x("UPDATE point SET verified='vérifié', verified_at=?, verify_detail=? WHERE id=?",
             (int(time.time()), json.dumps(detail), point['id']))
        db.audit(ctx.session['actor'], '-', 'point.tester', point['vm_name'], {'point': point['id'], 'ok': True})
        return detail
    except BaseException as e:
        detail['ok'] = False
        detail['error'] = str(e)
        db.x("UPDATE point SET verified='échec du test', verified_at=?, verify_detail=? WHERE id=?",
             (int(time.time()), json.dumps(detail), point['id']))
        raise
    finally:
        if added_addr:
            _ip(['addr', 'del', added_addr, 'dev', config.LAB_IFACE])
        if created:
            _destroy(vmrow, created['moid'], ctx)


def _destroy(vmrow, moid: str, ctx):
    c = vsphere.open_vc(vmrow['vcenter_id'] if vmrow else None)
    try:
        vm = c.by_moid(vim.VirtualMachine, moid)
        name = vm.name
        if '-kastel-test-' not in name:
            raise RuntimeError(f'suppression refusée : {name} n\'est pas une VM de test kastel')
        if vm.runtime.powerState == 'poweredOn':
            c.wait(vm.PowerOffVM_Task(), 'arrêt de la VM de test')
        c.wait(vm.Destroy_Task(), 'suppression de la VM de test')
        ctx.log(f'VM de test {name} arrêtée et supprimée')
    except Exception as e:  # noqa: BLE001 - le résultat du test reste acquis ; la VM restante est signalée
        ctx.log(f'VM de test non supprimée : {e}')
        db.alert('warning', 'test', moid, f'VM de test non supprimée : {e}')
    finally:
        c.close()


TEST_NAME = re.compile(r'-kastel-test-\d{8}T\d{6}Z$')


def cleanup_orphans(c) -> list[str]:
    """Au démarrage du service (aucune session en cours) : VM de test laissées par une session interrompue
    (nom « …-kastel-test-<point> » ET annotation de restauration kastel) arrêtées et supprimées ; adresses IPv4
    retirées de la carte de test ; points « test en cours » remis à « non vérifié »."""
    gone = []
    for vm in c.view(vim.VirtualMachine):
        try:
            name, note = vm.name, vm.config.annotation if vm.config else ''
        except vmodl.fault.ManagedObjectNotFound:
            continue
        if TEST_NAME.search(name) and 'Restaurée par kastel' in (note or ''):
            if vm.runtime.powerState == 'poweredOn':
                c.wait(vm.PowerOffVM_Task(), 'arrêt de la VM de test orpheline')
            c.wait(vm.Destroy_Task(), 'suppression de la VM de test orpheline')
            gone.append(name)
    _ip(['-4', 'addr', 'flush', 'dev', config.LAB_IFACE])
    db.x("UPDATE point SET verified='non vérifié' WHERE verified='test en cours'")
    for n in gone:
        db.audit('kastel', '-', 'test.nettoyage', n)
    return gone


def submit(point_id: str, actor: str, network: str | None = None) -> str:
    p = db.one('SELECT * FROM point WHERE id=? AND forgotten IS NULL', (point_id,))
    if not p:
        raise RuntimeError('point inconnu')
    return jobs.submit('test', f'test:{p["vm_uuid"]}', p['vm_name'], actor, {'point_id': point_id,
                                                                             'network': network})
