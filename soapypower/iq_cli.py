"""Bounded raw IQ recording for one satellite transmitter (receive only).

The recorder tunes a SoapySDR receiver, optionally shifts the carrier to baseband, low-pass filters and decimates
with a streaming FIR, and writes little-endian complex64 samples (``iq.cf32``) beside a manifest (``result.json``).
Dropped samples, clipping and the SHA-256 of the file are recorded so a decode can state what it was given.
The saved file is decoded offline by ``soapypower.packet_radio`` (see ``decode_file``); nothing here transmits.
"""

import argparse
import datetime
import hashlib
import json
import math
import sys
import time
from pathlib import Path

SCHEMA = 'iq-recording-v1'
MAX_OUTPUT_SAMPLES = 20_000_000  # 160 MB of complex64
CLIP_LEVEL = 0.98
CF32_NAME = 'iq.cf32'


class Decimator:
    """Streaming mix + FIR low-pass + integer decimation; state carries across blocks."""

    def __init__(self, factor, offset_hz=0.0, rate_hz=1.0, taps=None):
        import numpy as np
        from scipy.signal import firwin

        if type(factor) is not int or not 1 <= factor <= 1000:
            raise ValueError('Decimation must be an integer between 1 and 1000')
        self.np = np
        self.factor = factor
        self.rate = float(rate_hz)
        self.offset = float(offset_hz)
        count = taps or (16 * factor + 1 if factor > 1 else 1)
        self.taps = firwin(count, 0.8 / factor) if factor > 1 else np.ones(1)
        self.state = np.zeros(len(self.taps) - 1, dtype=np.complex128)
        self.position = 0  # absolute input index, for phase-continuous mixing and decimation phase

    def push(self, block):
        np = self.np
        x = np.asarray(block, dtype=np.complex128)
        n = len(x)
        if self.offset:
            t = (self.position + np.arange(n)) / self.rate
            x = x * np.exp(-2j * np.pi * self.offset * t)
        if self.factor == 1:
            self.position += n
            return x.astype(np.complex64)
        from scipy.signal import lfilter

        y, self.state = lfilter(self.taps, [1.0], x, zi=self.state)
        first = (-self.position) % self.factor
        self.position += n
        return y[first :: self.factor].astype(np.complex64)


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def record(blocks, out_dir, meta, decimator, max_samples=MAX_OUTPUT_SAMPLES, clock=time.time):
    """Write decimated IQ from an iterable of (samples, overflow_count) blocks and return the manifest."""
    import numpy as np

    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / CF32_NAME
    digest = hashlib.sha256()
    written = clipped = raw_samples = dropped = 0
    peak = 0.0
    power = 0.0
    started = utc()
    t0 = clock()
    with open(path, 'wb') as handle:
        for samples, overflows in blocks:
            raw = np.asarray(samples)
            raw_samples += len(raw)
            dropped += int(overflows)
            if len(raw):
                level = np.maximum(abs(raw.real), abs(raw.imag))
                clipped += int(np.count_nonzero(level >= CLIP_LEVEL))
                peak = max(peak, float(level.max()))
            out = decimator.push(raw)
            if written + len(out) > max_samples:
                out = out[: max_samples - written]
            if len(out):
                data = out.astype('<c8').tobytes()
                handle.write(data)
                digest.update(data)
                written += len(out)
                power += float(np.sum(abs(out.astype(np.complex128)) ** 2))
            if written >= max_samples:
                break
    out_rate = decimator.rate / decimator.factor
    manifest = dict(
        meta,
        schema=SCHEMA,
        file=CF32_NAME,
        format='cf32',
        started_utc=started,
        wall_seconds=round(clock() - t0, 3),
        input_samples=raw_samples,
        samples=written,
        sample_rate_hz=out_rate,
        duration_s=written / out_rate if out_rate else 0.0,
        mean_power=power / written if written else 0.0,
        peak_abs=peak,
        clipped_input_samples=clipped,
        overflow_events=dropped,
        sha256=digest.hexdigest(),
        bytes=written * 8,
        scope='Raw receive IQ after digital mixing and FIR decimation. Not RF-calibrated; no packet has been decoded.',
    )
    return manifest


def soapy_blocks(device, freq, rate, gain, antenna, seconds, block=65536):
    """Yield (samples, overflows) from a SoapySDR device for ``seconds`` of input."""
    import numpy as np
    import SoapySDR
    from SoapySDR import SOAPY_SDR_CF32, SOAPY_SDR_RX

    sdr = SoapySDR.Device(device)
    try:
        sdr.setSampleRate(SOAPY_SDR_RX, 0, rate)
        sdr.setFrequency(SOAPY_SDR_RX, 0, freq)
        if antenna:
            sdr.setAntenna(SOAPY_SDR_RX, 0, antenna)
        sdr.setGain(SOAPY_SDR_RX, 0, gain)
        stream = sdr.setupStream(SOAPY_SDR_RX, SOAPY_SDR_CF32)
        sdr.activateStream(stream)
        buffer = np.empty(block, dtype=np.complex64)
        wanted = int(seconds * rate)
        got = 0
        try:
            while got < wanted:
                status = sdr.readStream(stream, [buffer], min(block, wanted - got), timeoutUs=1_000_000)
                if status.ret > 0:
                    got += status.ret
                    yield buffer[: status.ret].copy(), 0
                elif status.ret == SoapySDR.SOAPY_SDR_OVERFLOW:
                    yield buffer[:0], 1
                elif status.ret != SoapySDR.SOAPY_SDR_TIMEOUT:
                    raise RuntimeError('SoapySDR stream error %d' % status.ret)
        finally:
            sdr.deactivateStream(stream)
            sdr.closeStream(stream)
    finally:
        del sdr


def setup_argument_parser():
    p = argparse.ArgumentParser(
        prog='soapypower.iq_cli',
        description='Record bounded raw IQ for a satellite pass transmitter (receive only).',
    )
    p.add_argument('--device', required=True, help='SoapySDR device selector, e.g. driver=uhd,type=b200')
    p.add_argument('--freq', required=True, type=float, help='Centre frequency in Hz')
    p.add_argument('--rate', type=float, default=250000.0, help='Receiver sample rate in samples per second')
    p.add_argument('--decimate', type=int, default=1, help='Integer decimation applied before writing')
    p.add_argument('--offset-hz', type=float, default=0.0, help='Baseband shift applied before decimation, in Hz')
    p.add_argument('--gain', type=float, default=30.0, help='Receiver gain in dB')
    p.add_argument('--antenna', default='RX2', help='Receiver antenna port')
    p.add_argument('--duration', type=float, default=20.0, help='Recording length in seconds')
    p.add_argument('--baud', type=float, default=9600.0, help='Symbol rate hint stored for the decoder')
    p.add_argument('--modulation', choices=['fsk', 'bpsk'], default='fsk', help='Modulation hint stored for the decoder')
    p.add_argument('--norad', type=int, default=0, help='NORAD catalog number of the target, 0 for none')
    p.add_argument('--transmitter-id', default='', help='SatNOGS transmitter id of the target')
    p.add_argument('--label', default='', help='Short free-text label stored with the recording')
    p.add_argument('-o', '--output', required=True, help='Manifest path (managed by the job runner)')
    return p


def validate(args):
    out_rate = args.rate / args.decimate if args.decimate else 0
    if not all(math.isfinite(v) for v in (args.freq, args.rate, args.offset_hz, args.gain, args.duration, args.baud)):
        raise ValueError('All numeric options must be finite')
    if not 1e6 <= args.freq <= 6e9:
        raise ValueError('Centre frequency must be 1 MHz to 6 GHz')
    if not 10000 <= args.rate <= 20e6:
        raise ValueError('Receiver rate must be 10 kS/s to 20 MS/s')
    if not 1 <= args.decimate <= 1000 or args.rate / args.decimate < 4000:
        raise ValueError('Decimation must leave at least 4 kS/s')
    if not 1 <= args.duration <= 600:
        raise ValueError('Duration must be 1 to 600 seconds')
    if abs(args.offset_hz) >= args.rate * 0.45:
        raise ValueError('Baseband shift must stay inside the receiver passband')
    if args.duration * out_rate > MAX_OUTPUT_SAMPLES:
        raise ValueError('Recording exceeds %d output samples; shorten it or decimate more' % MAX_OUTPUT_SAMPLES)
    if not 100 <= args.baud <= 100000 or 4 * args.baud > out_rate:
        raise ValueError('Output rate must be at least four samples per symbol')
    return out_rate


def main(argv=None, blocks=None):
    args = setup_argument_parser().parse_args(argv)
    try:
        validate(args)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    meta = dict(
        center_hz=args.freq,
        receiver_rate_hz=args.rate,
        decimation=args.decimate,
        offset_hz=args.offset_hz,
        gain_db=args.gain,
        antenna=args.antenna,
        requested_seconds=args.duration,
        baud=args.baud,
        modulation=args.modulation,
        norad=args.norad or None,
        transmitter_id=args.transmitter_id or None,
        label=args.label[:200] or None,
    )
    target = Path(args.output)
    decimator = Decimator(args.decimate, args.offset_hz, args.rate)
    if blocks is None:
        blocks = soapy_blocks(args.device, args.freq, args.rate, args.gain, args.antenna, args.duration)
    manifest = record(blocks, target.parent, meta, decimator)
    target.write_text(json.dumps(manifest, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps({k: manifest[k] for k in ('samples', 'sample_rate_hz', 'overflow_events', 'clipped_input_samples')}))
    return 0 if manifest['samples'] else 3


if __name__ == '__main__':
    sys.exit(main())
