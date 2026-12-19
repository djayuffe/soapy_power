import base64
import binascii
import io
import json

import numpy as np
import pytest

from soapypower.packet_radio import crc_x25,decode,deframe,radial_velocity,request


def frame_bytes(message=b'Hello satellite'):
    def address(name,last):return bytes(ord(c)<<1 for c in name.ljust(6))+bytes([0x60|last])
    payload=address('APRS',0)+address('N0CALL',1)+b'\x03\xf0'+message
    # Independent MSB-first CRC primitive with bit-reflected bytes/result.
    reflect=lambda b:int(f'{b:08b}'[::-1],2)
    crc=binascii.crc_hqx(bytes(reflect(b) for b in payload),0xffff)
    crc=int(f'{crc:016b}'[::-1],2)^0xffff
    return payload,crc.to_bytes(2,'little')


def bits_for_frame(scramble=False,nrzi=True):
    payload,fcs=frame_bytes();raw=[];ones=0
    for byte in payload+fcs:
        for k in range(8):
            b=(byte>>k)&1;raw.append(b);ones=ones+1 if b else 0
            if ones==5:raw.append(0);ones=0
    flag=[0,1,1,1,1,1,1,0]
    bits=np.array(flag*40+raw+flag*16,dtype=np.uint8)
    if scramble:
        wire=np.zeros(len(bits),dtype=np.uint8)
        for i,b in enumerate(bits):wire[i]=b^(wire[i-12] if i>=12 else 0)^(wire[i-17] if i>=17 else 0)
        bits=wire
    if nrzi:
        wire=[];state=0
        for b in bits:
            if b==0:state^=1
            wire.append(state)
        bits=np.array(wire,dtype=np.uint8)
    return bits,payload


def test_crc_and_radial_sign_convention():
    assert crc_x25(b'123456789')==0x906e
    assert radial_velocity(435001000,435000000)['radial_velocity_m_s']<0
    assert radial_velocity(434999000,435000000)['radial_velocity_m_s']>0
    assert radial_velocity(435001000,435000000,1000)['radial_velocity_m_s']==0
    assert radial_velocity(435000000,435000000,uncertainty_hz=10)['uncertainty_m_s']>0
    with pytest.raises(ValueError):radial_velocity(float('nan'),435e6)


@pytest.mark.parametrize('modulation',['fsk','bpsk'])
@pytest.mark.parametrize('scramble',[False,True])
def test_saved_iq_recovers_crc_valid_ax25_with_noise_offset_and_phase(modulation,scramble):
    bits,payload=bits_for_frame(scramble=scramble)
    baud=1200;fs=19200;sps=16
    symbols=np.repeat(2*bits.astype(float)-1,sps)
    t=np.arange(len(symbols))/fs
    if modulation=='fsk':iq=np.exp(1j*np.cumsum(2*np.pi*(symbols*baud*.5+130)/fs))
    else:iq=symbols*np.exp(1j*(.6+2*np.pi*130*t))
    rng=np.random.default_rng(42);iq=iq+.03*(rng.normal(size=len(iq))+1j*rng.normal(size=len(iq)))
    result=decode(iq,fs,baud=baud,modulation=modulation,offset_hz=0,g3ruh=scramble)
    assert result['packet_count']==1,result
    packet=result['packets'][0]
    assert packet['frame_hex']==payload.hex() and packet['crc_valid']
    assert packet['source']=='N0CALL-0' and packet['destination']=='APRS-0'
    assert packet['information_text']=='Hello satellite'


def test_crc_rejection_noise_and_input_validation():
    bits,_=bits_for_frame(nrzi=False)
    # Change an information bit without altering its original FCS.
    bits[40*8+16*8+2]^=1
    assert deframe(bits)[0]==[]
    noise=np.random.default_rng(2).normal(size=20000)+1j*np.random.default_rng(3).normal(size=20000)
    assert decode(noise,19200,baud=1200,modulation='bpsk')['packet_count']==0
    for iq in [np.zeros(1000,dtype=complex),np.zeros((2,1000),dtype=complex),np.full(1000,complex(float('nan'),0))]:
        with pytest.raises(ValueError):decode(iq,19200,baud=1200)
    with pytest.raises(ValueError):decode(noise,19200,baud=9600)


def test_request_cf32_and_npy_are_equivalent():
    bits,payload=bits_for_frame(nrzi=False);iq=np.repeat(2*bits.astype(float)-1,16).astype('complex64')
    options=dict(sample_rate_hz=19200,baud=1200,modulation='bpsk',line_code='nrz')
    raw=base64.b64encode(iq.astype('<c8').tobytes()).decode()
    cf=request(dict(iq_base64=raw,format='cf32',**options))
    stream=io.BytesIO();np.save(stream,iq)
    npy=request(dict(iq_base64=base64.b64encode(stream.getvalue()).decode(),format='npy',**options))
    assert cf['packets'][0]['frame_hex']==npy['packets'][0]['frame_hex']==payload.hex()
