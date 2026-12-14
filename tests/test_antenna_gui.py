import json
import urllib.error

import pytest

from soapypower import antenna
from test_gui_horizon import server, get, post  # noqa: F401


def test_profile_api_preview_save_export_and_clear(server):
    control,url=server
    assert not json.loads(get(url+'/api/antenna').read())['configured']
    p=antenna.default()
    preview=json.loads(post(control,url,'/api/antenna',dict(action='preview',profile=p)).read())
    assert len(preview['preview']['net_gain_dbi'])==36*19
    assert not antenna.status(control.sessions)['configured']
    result=json.loads(post(control,url,'/api/antenna',dict(action='save',profile=p)).read())
    assert result['sha256']==antenna.digest(p)
    assert json.loads(get(url+'/api/antenna').read())['configured']
    original=(control.sessions/'qth.json').read_bytes()
    p['cable_loss_db']=-5
    with pytest.raises(urllib.error.HTTPError) as error:
        post(control,url,'/api/antenna',dict(action='save',profile=p))
    assert error.value.code==400
    assert (control.sessions/'qth.json').read_bytes()==original
    with pytest.raises(urllib.error.HTTPError) as error:
        post(control,url,'/api/antenna',dict(action='clear'),token='bad')
    assert error.value.code==403
    assert json.loads(post(control,url,'/api/antenna',dict(action='clear')).read())['configured'] is False


def test_wire_compile_api_and_large_gain_grid_request(server):
    control,url=server
    response=json.loads(post(control,url,'/api/antenna/compile',dict(frequencies_mhz=[430,435,440])).read())
    p=response['profile']
    assert p['pattern']['kind']=='prescribed-current' and p['geometry']['paths_enu_m']
    assert len(json.dumps(p))>16384
    saved=json.loads(post(control,url,'/api/antenna',dict(action='save',profile=p)).read())
    assert saved['sha256']==antenna.digest(p)
    assert saved['profile']['geometry']['parameters']['phase_deg']==90
    assert get(url+'/antenna-model.js').status==200
    assert get(url+'/antenna.js').status==200


def test_frozen_profile_api_does_not_use_current_model(server):
    control,url=server
    folder=control.sessions/'superscan-20261213-010000';ref=folder/'reference';ref.mkdir(parents=True)
    p=antenna.default();(ref/'qth.json').write_text(json.dumps(dict(antenna=p)))
    current=antenna.default();current['cable_loss_db']=9;antenna.save(control.sessions,current)
    result=json.loads(get(url+'/api/antenna?session='+folder.name).read())
    assert result['profile']['cable_loss_db']==0 and result['reference_scope']=='frozen observer'


def test_antenna_only_snapshot_and_termination_override_live_profile(server):
    control,url=server
    antenna.save(control.sessions,antenna.default())
    folder=control.sessions/'expert-20261213-010000-1234abcd';folder.mkdir()
    frozen=antenna.freeze(control.sessions,folder,'terminated')
    p=antenna.default();p['cable_loss_db']=6;antenna.save(control.sessions,p)
    result=json.loads(get(url+'/api/antenna?session='+folder.name).read())
    assert result['reference_scope']=='frozen antenna snapshot'
    assert not result['active'] and result['profile']['cable_loss_db']==0
