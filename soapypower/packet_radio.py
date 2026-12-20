"""Bounded receive-only 2-FSK/BPSK -> HDLC/AX.25 CRC decoder for saved complex IQ.

No FEC, adaptive baud tracking, AFSK audio modem, or spacecraft telemetry schema.
Input frequency/Doppler correction is an explicit user assumption.
"""
import base64
import io
import json
import math
import sys
from fractions import Fraction

C = 299792458.0


def radial_velocity(observed_hz, reference_hz, bias_hz=0, uncertainty_hz=None):
    values=(observed_hz,reference_hz,bias_hz)
    if any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) for x in values) or observed_hz<=0 or reference_hz<=0:
        raise ValueError('Finite positive RF frequencies required')
    delta=observed_hz-reference_hz-bias_hz
    if abs(delta/reference_hz)>.001:raise ValueError('Frequency difference outside supported nonrelativistic range')
    if uncertainty_hz is not None and (isinstance(uncertainty_hz,bool) or not isinstance(uncertainty_hz,(int,float)) or not math.isfinite(uncertainty_hz) or uncertainty_hz<0):raise ValueError('Frequency uncertainty must be nonnegative')
    return dict(doppler_hz=delta,radial_velocity_m_s=-C*delta/reference_hz,uncertainty_m_s=None if uncertainty_hz is None else C*uncertainty_hz/reference_hz,convention='Positive is receding; one-way Doppler. Not orbital speed. Reference and receiver frequency errors are indistinguishable from Doppler.')


def crc_x25(data):
    crc=0xffff
    for byte in data:
        crc^=byte
        for _ in range(8):crc=(crc>>1)^0x8408 if crc&1 else crc>>1
    return crc^0xffff


def ax25(data):
    if len(data)<16:return None
    addresses=[];offset=0
    while offset+7<=len(data) and len(addresses)<10:
        raw=data[offset:offset+7]
        if any(x&1 for x in raw[:6]):return None
        call=''.join(chr(x>>1) for x in raw[:6]).rstrip()
        if not call or any(not (c.isascii() and (c.isupper() or c.isdigit())) for c in call):return None
        addresses.append(call+'-'+str((raw[6]>>1)&15));offset+=7
        if raw[6]&1:break
    else:return None
    if len(addresses)<2 or offset>=len(data):return None
    control=data[offset];offset+=1
    # UI frames carry PID; other AX.25 controls remain raw, without guessing a PID.
    pid=data[offset] if control&0xef==3 and offset<len(data) else None
    if pid is not None:offset+=1
    return dict(destination=addresses[0],source=addresses[1],via=addresses[2:],control=control,pid=pid,information_hex=data[offset:].hex(),information_text=''.join(chr(x) if 32<=x<127 else '.' for x in data[offset:]))


def deframe(bits):
    positions=[]
    shift=0
    for i,bit in enumerate(bits):
        shift=((shift<<1)|int(bit))&255
        if i>=7 and shift==0x7e:positions.append(i-7)
    packets=[];bad=0
    for first,last in zip(positions,positions[1:]):
        if last-first<8+18*8 or last-first>8+4096*10:continue
        raw=bits[first+8:last];out=[];ones=0;valid=True
        for bit in raw:
            bit=int(bit)
            if ones==5:
                if bit:valid=False;break
                ones=0;continue
            out.append(bit);ones=ones+1 if bit else 0
        if not valid or len(out)%8 or len(out)<18*8:continue
        data=bytes(sum(out[i+k]<<k for k in range(8)) for i in range(0,len(out),8))
        if crc_x25(data[:-2])!=int.from_bytes(data[-2:],'little'):bad+=1;continue
        parsed=ax25(data[:-2])
        if parsed is not None:packets.append(dict(bit_offset=first+8,frame_hex=data[:-2].hex(),fcs_hex=data[-2:].hex(),crc_valid=True,**parsed))
        if len(packets)>=128:break
    return packets,bad


def descramble(bits):
    import numpy as np
    out=np.asarray(bits,dtype=np.uint8).copy()
    # Self-synchronizing G3RUH polynomial x^17 + x^12 + 1, after NRZI decode.
    for i in range(17,len(out)):out[i]=bits[i]^bits[i-12]^bits[i-17]
    out[:17]=0 # state before the capture is unknown
    return out


def decode(samples, sample_rate_hz, baud=9600, modulation='fsk', offset_hz=0, drift_hz_s=0, line_code='auto', g3ruh=False):
    import numpy as np
    from scipy.signal import resample_poly
    x=np.asarray(samples)
    if x.ndim!=1 or x.dtype.kind!='c' or not 128<=len(x)<=1000000 or not np.isfinite(x).all():raise ValueError('IQ must contain 128–1,000,000 finite complex samples')
    fs=float(sample_rate_hz);baud=float(baud);offset=float(offset_hz);drift=float(drift_hz_s)
    if not all(math.isfinite(v) for v in (fs,baud,offset,drift)) or not 100<=baud<=100000 or not 4*baud<=fs<=20000000 or abs(offset)+abs(drift)*len(x)/fs>=fs*.45:
        raise ValueError('Invalid sample rate, baud or frequency correction')
    if modulation not in ('fsk','bpsk') or line_code not in ('auto','nrz','nrzi') or type(g3ruh) is not bool:raise ValueError('Choose 2-FSK/BPSK, NRZ/NRZI, and explicit G3RUH setting')
    target=8*baud
    if target>fs:raise ValueError('At least eight IQ samples per symbol required')
    t=np.arange(len(x),dtype=np.float64)/fs
    z=np.asarray(x,dtype=np.complex128)*np.exp(-2j*np.pi*(offset*t+.5*drift*t*t))
    if float(np.mean(abs(z)**2))<=1e-30:raise ValueError('Zero-power IQ cannot be demodulated')
    ratio=Fraction(target/fs).limit_denominator(10000)
    z=resample_poly(z,ratio.numerator,ratio.denominator);working=fs*ratio.numerator/ratio.denominator
    if len(z)<1280:raise ValueError('IQ duration is too short for an AX.25 frame at the declared baud')
    if abs(working/baud-8)>1e-6:raise ValueError('Sample rate cannot be represented at supported timing precision')
    residual=0.0
    if modulation=='bpsk':
        n=min(262144,1<<math.ceil(math.log2(len(z))))
        f=np.fft.fftfreq(n,1/working);power=abs(np.fft.fft(z*z,n))**2;allowed=abs(f)<=baud
        peak=int(np.argmax(np.where(allowed,power,0)));residual=float(f[peak]/2)
        z*=np.exp(-2j*np.pi*residual*np.arange(len(z))/working)
        phase=.5*np.angle(np.mean(z*z));soft=(z*np.exp(-1j*phase)).real
    else:
        soft=np.angle(z[1:]*z[:-1].conj())
        a,b=np.quantile(soft,[.2,.8])
        for _ in range(5):
            middle=(a+b)/2;lo=soft[soft<=middle];hi=soft[soft>middle]
            if len(lo) and len(hi):a=float(lo.mean());b=float(hi.mean())
        soft=soft-(a+b)/2
    smooth=np.convolve(soft,np.ones(8)/8,mode='valid');packets=[];bad=0;variants=0
    for timing in range(8):
        symbols=(smooth[timing::8]>0).astype(np.uint8)
        for inversion in (0,1):
            sliced=symbols^inversion
            for coding in (('nrz','nrzi') if line_code=='auto' else (line_code,)):
                bits=sliced if coding=='nrz' else (sliced[1:]==sliced[:-1]).astype(np.uint8)
                if g3ruh:bits=descramble(bits)
                found,failures=deframe(bits);bad+=failures;variants+=1
                for p in found:
                    at=(p.pop('bit_offset')+(1 if coding=='nrzi' else 0))/baud+timing/working
                    if any(q['frame_hex']==p['frame_hex'] and abs(q['time_from_start_s']-at)<3/baud for q in packets):continue
                    packets.append(dict(p,time_from_start_s=at,line_code=coding,timing_phase=timing,inverted=bool(inversion)))
    packets.sort(key=lambda p:p['time_from_start_s']);packets=packets[:128]
    return dict(schema='satellite-packets-v1',modulation=modulation,framing='AX.25 HDLC CRC-16/X.25',baud=baud,sample_rate_hz=fs,analyzed_samples=len(x),duration_s=len(x)/fs,offset_hz=offset,drift_hz_s=drift,residual_bpsk_offset_hz=residual,g3ruh=g3ruh,packets=packets,packet_count=len(packets),crc_failed_candidates=bad,timing_variants=variants,soft_symbols_preview=[float(v) for v in smooth[::max(1,len(smooth)//512)][:512]],scope='Experimental saved-IQ decoder: fixed declared baud, bounded timing-phase search and BPSK square-law carrier estimate. No FEC, adaptive timing, AFSK, higher-order PSK, encryption or spacecraft-specific telemetry parser. CRC verifies frame integrity, not satellite identity.')


def decode_file(path,sample_rate_hz,window=1000000,overlap_s=2.0,max_samples=20000000,**options):
    """Decode a saved little-endian CF32 recording in overlapping windows (the decoder itself takes 1M samples)."""
    import numpy as np
    fs=float(sample_rate_hz)
    raw=np.memmap(path,dtype='<c8',mode='r')
    total=len(raw)
    if total<128 or total>max_samples:raise ValueError('Recording must hold 128–%d complex samples'%max_samples)
    if not 128<=window<=1000000:raise ValueError('Invalid decode window')
    step=max(window//2,window-int(overlap_s*fs))
    packets=[];bad=0;variants=0;windows=0;first=None
    start=0
    while True:
        chunk=np.array(raw[start:start+window])
        if len(chunk)<128:break
        result=decode(chunk,fs,**options);windows+=1
        first=first or result
        bad+=result['crc_failed_candidates'];variants=max(variants,result['timing_variants'])
        earlier=list(packets)  # a transmission seen again in the overlap is the same frame at the same absolute time
        for p in result['packets']:
            at=p['time_from_start_s']+start/fs
            if any(q['frame_hex']==p['frame_hex'] and abs(q['time_from_start_s']-at)<4/float(options.get('baud',9600)) for q in earlier):continue
            packets.append(dict(p,time_from_start_s=at))
        if start+window>=total:break
        start+=step
    packets.sort(key=lambda p:p['time_from_start_s'])
    out=dict(first,packets=packets[:512],packet_count=len(packets[:512]),crc_failed_candidates=bad,timing_variants=variants,analyzed_samples=total,duration_s=total/fs,windows=windows,source='file')
    out.pop('soft_symbols_preview',None)
    return out


def request(data):
    import numpy as np
    if not isinstance(data,dict) or set(data)-{'iq_base64','format','sample_rate_hz','baud','modulation','offset_hz','drift_hz_s','line_code','g3ruh'}:raise ValueError('Unknown packet decoder fields')
    encoded=data.pop('iq_base64',None)
    if not isinstance(encoded,str) or len(encoded)>12000000:raise ValueError('IQ file exceeds upload budget')
    raw=base64.b64decode(encoded,validate=True)
    if len(raw)>8000128:raise ValueError('IQ file exceeds 1,000,000 complex64 samples')
    fmt=data.pop('format','cf32')
    if fmt=='npy':
        stream=io.BytesIO(raw);version=np.lib.format.read_magic(stream)
        if version==(1,0):shape,fortran,dtype=np.lib.format.read_array_header_1_0(stream)
        elif version==(2,0):shape,fortran,dtype=np.lib.format.read_array_header_2_0(stream)
        else:raise ValueError('Supported NPY versions are 1 and 2')
        if len(shape)!=1 or not 128<=shape[0]<=1000000 or dtype.kind!='c' or dtype.itemsize not in (8,16) or math.prod(shape)*dtype.itemsize>len(raw)-stream.tell():raise ValueError('Invalid or oversized complex NPY header')
        x=np.load(io.BytesIO(raw),allow_pickle=False)
        if not isinstance(x,np.ndarray) or x.dtype.kind!='c':raise ValueError('NPY must contain a complex vector')
    elif fmt=='cf32':
        if len(raw)%8:raise ValueError('CF32 byte count must be divisible by eight')
        x=np.frombuffer(raw,dtype='<c8')
    else:raise ValueError('Supported IQ files: complex NPY or little-endian CF32')
    return decode(x,**data)


if __name__=='__main__':
    try:print(json.dumps(request(json.load(sys.stdin)),allow_nan=False))
    except Exception as e:print(str(e),file=sys.stderr);raise SystemExit(2) from e
