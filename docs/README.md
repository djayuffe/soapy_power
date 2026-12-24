# Documentation

Start with the [project overview](../README.md). Changes per release are in the [changelog](../CHANGELOG.md).

Current release: [1.15.1 - fixes, features, upgrade notes and validation](RELEASE_1.15.1.md).

## Getting started

| Guide | Covers |
| --- | --- |
| [Command-line reference](CLI_REFERENCE.md) | `soapy_power` options, numerical and radio conventions, where each measurement workflow is documented |
| [Local receiver workspace](GUI.md) | The browser console: scans, controls, session library, session atlas, diagnostics |
| [Satellite superscan](SUPERSCAN.md) | Satellite-band survey, Doppler tracking, identification, unknown downlinks, session synthesis |

## Receiver console and satellites

| Guide | Covers |
| --- | --- |
| [Measurement workbench](GUI_WORKBENCH.md) | Expert acquisition, calibration, telemetry, phase/noise and spur diagnostics |
| [SatNOGS in the receiver console](SATNOGS_GUI.md) | Pass planning, transmitter selection, live predictions, shared UTC clock and world map |
| [Satellite radio tools](SATELLITE_RADIO.md) | Satellite icons/photos, measured Doppler velocity and saved-IQ FSK/BPSK packet decoding |
| [Orbit theatre](ORBIT_THEATRE.md) | Live 3D view: cameras, controls, and what is real |
| [Screenshots](SCREENSHOTS.md) | The workspace in pictures, with synthetic data |
| [Meta-analysis](META_ANALYSIS.md) | Every session together: chance-tested matches, pooled offsets, receiver stability |
| [Satellite traceback](SATELLITE_TRACEBACK.md) | NORAD/COSPAR source evidence, GCAT imports, capture-time Doppler comparison |
| [Doppler evidence](DOPPLER_EVIDENCE.md) | Evidence gates, trace tiers and report navigation in native and automatic reports |
| [3D radio observatory](OBSERVATORY.md) | Retained tracks, PSD samples and sky geometry in 3D; exports |
| [Terrain horizon and GeoQFH](HORIZON_GEOQFH.md) | Kartverket horizon mask, the GeoQFH observatory and mask publishing |
| [Terrain, sky and sea in 3D](SKY_TERRAIN_3D.md) | Terrain, celestial overlays, map context, sea surface and physical receive geometry |
| [QFH modelling](QFH_MODELLING.md) | Receive-antenna scenarios, gain grids, wire geometry and frozen profiles |

## Calibration and measurement

| Guide | Covers |
| --- | --- |
| [Complete measurement procedure](CALIBRATION_STEPS.md) | The calibration sequence from first scan to measured references |
| [Practical calibration](CALIBRATION.md) | Terminations, hot/cold, tone and noise references |
| [Automatic calibration](AUTO_CALIBRATION.md) | Capability discovery, guided and automatic source-hook capture |
| [Noise calibration audit](NOISE_CALIBRATION_AUDIT.md) | `soapy_power_noise_audit` and IQ diagnostics |
| [Receiver characterization](RECEIVER_CHARACTERIZATION.md) | Receiver and external-LNA noise and gain |
| [Equalization](EQUALIZATION.md) | Optional relative PSD equalization |
| [Flattening](FLATTENING.md) | Measured FFT response flattening |
| [Passive references](PASSIVE_REFERENCES.md) | Passive references and overlapping IF calibration |
| [Measurement roadmap](MEASUREMENT_ROADMAP.md) | From scanning to defensible RF measurements |

## Devices, theory and analysis

| Guide | Covers |
| --- | --- |
| [SDR device guide](SDR_DEVICE_GUIDE.md) | Hardware characteristics and calibration choices |
| [Ettus / USRP](ETTUS.md) | Discovery, clocks, reference lock and calibration |
| [bladeRF](BLADERF.md) | bladeRF RX calibration and manual DC/IQ controls |
| [Radio theory](RADIO_THEORY.md) | Architecture, DC treatment, power calibration and the mathematical contracts |
| [Spurs](SPURS.md) | Signal, spur and noise-floor analysis for direct-conversion receivers |
| [Experiments](EXPERIMENTS.md) | Automated 100–300 MHz experiments and instrument control |

## Operations and development

| Guide | Covers |
| --- | --- |
| [Operations](OPERATIONS.md) | Measurement and maintenance routines |
| [Development](DEVELOPMENT.md) | Local checks, CI, build and release routine |
| [Audits](audits/README.md) | Every audit, what it fixed and what remains open |

## Examples

[Ettus](../examples/ettus/README.md), [bladeRF](../examples/bladerf/README.md), [RTL-SDR](../examples/rtlsdr/README.md),
[receiver quality](../examples/receiver_quality/README.md) and the synthetic [spur demonstration](spurs-demo/README.md).
`results/` holds report outputs from November 2026 campaigns; see the [audit index](audits/README.md#open-items) before adding to it.
