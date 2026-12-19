import base64
import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from test_gui_horizon import get,post
from test_packet_radio import bits_for_frame

ROOT=Path(__file__).resolve().parents[1]


def test_icons_exist_for_unknown_and_known_norad_without_network(server):
    control,url=server
    for norad in (1,25544,69101,999999):
        response=get(url+'/api/satellites/icon?norad='+str(norad))
        assert response.headers['Content-Type']=='image/svg+xml'
        text=response.read().decode();assert 'NORAD '+str(norad) in text and 'illustrative' in text
    assert get(url+'/satellite-radio.js').status==200


def test_saved_iq_packet_decoder_api_is_cpu_only_and_does_not_publish(server):
    control,url=server
    bits,payload=bits_for_frame(nrzi=False);iq=np.repeat(2*bits.astype(float)-1,16).astype('<c8')
    data=dict(iq_base64=base64.b64encode(iq.tobytes()).decode(),format='cf32',sample_rate_hz=19200,baud=1200,modulation='bpsk',line_code='nrz')
    before=set(control.sessions.iterdir())
    result=json.loads(post(control,url,'/api/radio/decode',data).read())
    assert result['packet_count']==1 and result['packets'][0]['frame_hex']==payload.hex()
    assert set(control.sessions.iterdir())==before
    assert not control.action_lock.locked() and not control.radio_decode_lock.locked()


def test_velocity_peak_and_kiss_frontend_math(tmp_path):
    script=tmp_path/'radio.cjs'
    script.write_text('require('+json.dumps(str(ROOT/'soapypower/web/satellite-radio.js'))+');'+r'''
const assert=require('assert'),M=SatelliteRadioMath;
assert(M.velocity(435001000,435000000).radial_m_s<0);assert(M.velocity(434999000,435000000).radial_m_s>0);assert.equal(M.velocity(435001000,435000000,1000).radial_m_s,0);
const f=Array.from({length:101},(_,i)=>435000000+(i-50)*100),p=f.map((_,i)=>-90+30*Math.exp(-.5*((i-53.2)/1)**2));const peak=M.peak({frequencies_hz:f,power:p},435000000);assert(peak&&Math.abs(peak.hz-435000320)<30);assert.equal(M.peak({frequencies_hz:f,power:f.map(()=>-90)},435000000),null);
assert.deepEqual(Array.from(M.kiss([{frame_hex:'00c0db01'}])),[192,0,0,219,220,219,221,1,192]);
''')
    subprocess.run(['node',str(script)],check=True,capture_output=True)
