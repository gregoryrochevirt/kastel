"""Plugin du vSphere Client : rôle kastel d'après les privilèges vCenter, identifiants d'objets, manifeste."""
import json

import pytest

from kastel import plugin


@pytest.mark.parametrize('privs, role', [
    ({}, None),
    ({'Kastel.View': False, 'Kastel.Operate': False, 'Kastel.Admin': False}, None),
    ({'Kastel.View': True}, 'reader'),
    ({'Kastel.View': True, 'Kastel.Operate': True}, 'operator'),
    ({'Kastel.Operate': True}, 'operator'),
    ({'Kastel.View': True, 'Kastel.Operate': True, 'Kastel.Admin': True}, 'admin'),
    ({'Kastel.Admin': True}, 'admin'),
])
def test_role_from_privileges(privs, role):
    assert plugin.role_from_privileges(privs) == role


def test_parse_urn():
    g = 'A72153A8-D653-4BBD-8CAF-8C42D75610FD'
    assert plugin.parse_urn(f'urn:vmomi:VirtualMachine:vm-12:{g}') == ('VirtualMachine', 'vm-12', g.lower())
    assert plugin.parse_urn(f'urn:vmomi:Folder:group-v3:{g}')[0] == 'Folder'
    for bad in ('', 'vm-12', f'urn:vmomi:Datastore:datastore-1:{g}', f'urn:vmomi:VirtualMachine:vm 1:{g}',
                'urn:vmomi:VirtualMachine:vm-12:pas-un-guid', f'urn:vmomi:VirtualMachine:vm-12:{g}x'):
        with pytest.raises(plugin.PluginError):
            plugin.parse_urn(bad)


def _ids(o, out):
    if isinstance(o, dict):
        if 'id' in o and isinstance(o['id'], str):
            out.append(o['id'])
        if 'navigationId' in o:
            out.append(o['navigationId'])
        for v in o.values():
            _ids(v, out)
    elif isinstance(o, list):
        for v in o:
            _ids(v, out)
    return out


def _keys(o, out):
    if isinstance(o, dict):
        for k, v in o.items():
            if k in ('labelKey', 'titleKey', 'nameKey', 'accessibilityTitleKey'):
                out.append(v)
            _keys(v, out)
    elif isinstance(o, list):
        for v in o:
            _keys(v, out)
    return out


def test_manifest_structure():
    m = plugin.manifest()
    json.dumps(m)
    assert m['manifestVersion'] == '1.2.0' and m['requirements']['plugin.api.version'] == '1.2.0'
    # « Folder » est refusé par le vSphere Client 8.0.3 dans un manifeste de remote plugin (plugin en échec)
    assert set(m['objects']) == {'VirtualMachine', 'Datacenter', 'ClusterComputeResource'}
    ids = _ids(m, [])
    assert len(ids) == len(set(ids)), 'identifiants dupliqués dans le manifeste'
    defs = m['definitions']['i18n']['definitions']
    for k in _keys(m, []):
        assert k in defs, k
        assert defs[k]['en-US'] and defs[k]['fr-FR']
    vm_actions = [a['trigger']['uri'] for a in m['objects']['VirtualMachine']['menu']['actions'] if 'trigger' in a]
    assert vm_actions == ['ui/index.html#/action/sla', 'ui/index.html#/action/backup', 'ui/index.html#/action/restore',
                          'ui/index.html#/action/files', 'ui/index.html#/action/test']
    assert not any(a.get('trigger', {}).get('uri', '').endswith('/sla')
                   for a in m['objects']['ClusterComputeResource']['menu']['actions'])
    for t in ('VirtualMachine', 'Datacenter', 'ClusterComputeResource'):
        assert m['objects'][t]['monitor']['views'][0]['uri'] == 'ui/index.html#/objet'


def test_extension_privileges():
    e = plugin.extension('198.51.100.10', 443, 'AA:' * 31 + 'AA', None)
    assert e.key == plugin.EXTENSION_KEY
    assert [p.privID for p in e.privilegeList] == ['Kastel.View', 'Kastel.Operate', 'Kastel.Admin']
    assert e.client[0].url == 'https://198.51.100.10:443/plugin/plugin.json'
    assert e.client[0].type == 'vsphere-client-remote' and e.server[0].type == 'MANIFEST_SERVER'
    locs = {r.locale: {kv.key for kv in r.data} for r in e.resourceList}
    for loc in ('en', 'fr'):
        assert {'Kastel.label', 'Kastel.View.label', 'Kastel.Admin.summary'} <= locs[loc]
    assert plugin.manifest_url('fd00::1', 8443) == 'https://[fd00::1]:8443/plugin/plugin.json'


def test_split_public_url():
    assert plugin.split_public_url('https://198.51.100.10') == ('198.51.100.10', 443)
    assert plugin.split_public_url('https://kastel.example.org:8443/') == ('kastel.example.org', 8443)
    assert plugin.split_public_url('https://[fd00::1]:9443') == ('fd00::1', 9443)
    for bad in ('http://198.51.100.10', 'https://a b', 'https://x:99999', 'https://x/chemin'):
        with pytest.raises(plugin.PluginError):
            plugin.split_public_url(bad)
