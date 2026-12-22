"""Provenance for satellite traceback: where each input came from, and the references behind the method.

Only facts that the archive itself records (file, SHA-256, snapshot metadata) are stated as measured; provider
names and links describe where a file type normally comes from and carry no licence claim - follow each terms page."""

PROVIDERS = {
    'satdb/satellites.json': ('SatNOGS DB', 'Satellite identity, status and object type', 'https://db.satnogs.org/', 'https://db.satnogs.org/'),
    'satdb/transmitters.json': ('SatNOGS DB', 'Reported transmitters and downlink frequencies (reports, not verified reception)', 'https://db.satnogs.org/', 'https://db.satnogs.org/'),
    'satdb/tle.json': ('Two-line element sets', 'Orbital elements used for propagation', 'https://celestrak.org/NORAD/elements/', 'https://celestrak.org/'),
    'satdb/catalog.json': ('Orbital element catalogue', 'Orbital elements used for propagation', 'https://celestrak.org/', 'https://celestrak.org/'),
    'catalog/catalog.json': ('Orbital element catalogue', 'Orbital elements used for propagation', 'https://celestrak.org/', 'https://celestrak.org/'),
    'gcat/objects.json': ("GCAT (J. McDowell)", 'Launch and object records, COSPAR designators', 'https://planet4589.org/space/gcat/', 'https://planet4589.org/space/gcat/'),
    'external/satcat.json': ('CelesTrak SATCAT', 'Object type, status, owner, launch and decay; fetched after the capture', 'https://celestrak.org/satcat/search.php', 'https://celestrak.org/usage-policy.php'),
    'external/space-weather.json': ('GFZ Potsdam', 'Kp and F10.7 around the capture', 'https://kp.gfz.de/en/', 'https://kp.gfz.de/en/'),
    'external/receptions': ('SatNOGS Network', 'What other ground stations heard; fetched after the capture', 'https://network.satnogs.org/', 'https://network.satnogs.org/'),
    'satellite-claims.json': ('Imported assertions', 'Third-party claims; independent verification required', None, None),
}
METHOD = [
    dict(topic='Orbit propagation', text='SGP4 with two-line elements, evaluated at each observed sample time.',
         reference='F. R. Hoots and R. L. Roehrich, Spacetrack Report No. 3 (1980); D. A. Vallado et al., "Revisiting Spacetrack Report #3", AIAA 2006-6753.'),
    dict(topic='Doppler model', text='Observed frequency = carrier x (1 - range_rate / c); one carrier is fitted, with no clock shift or free drift.',
         reference='Standard first-order Doppler relation; c = 299792458 m/s.'),
    dict(topic='Diagnostics', text='Point scatter from neighbouring samples; best timing offset with the carrier refitted; share of block-resampled traces won. None of them changes the ranking.',
         reference='soapypower/trace_analysis.py'),
    dict(topic='Ranking', text='RMS of observed minus predicted Hz per eligible object, compared with the RMS of a constant carrier. Descriptive, not an identity probability.',
         reference='See the limitations listed in the dossier.'),
]


def describe(row):
    """One source-register entry from an Archive.sources row."""
    name = row.get('file', '')
    provider, role, url, terms = PROVIDERS.get('external/receptions' if name.startswith('external/receptions/') else name, ('Local file', 'Archive input', None, None))
    snap = row.get('snapshot') or {}
    when = next((snap[k] for k in ('retrieved_utc', 'fetched_utc', 'generated_utc', 'snapshot_utc', 'updated_utc', 'created_utc') if snap.get(k)), None)
    return dict(file=name, provider=provider, role=role, url=url, terms_url=terms, sha256=row.get('sha256'),
                snapshot_utc=when, snapshot=snap or None)


def register(archive_sources, trace_origin=None, observed=None):
    """The complete source register for a dossier: archive files, the observed trace, and the method references."""
    entries = [describe(r) for r in archive_sources]
    if trace_origin or observed:
        entries.append(dict(file='observed trace', provider='This capture session', role='Observed carrier samples (UTC Unix seconds, Hz)',
                            origin=trace_origin, sha256=(observed or {}).get('sha256'), samples=(observed or {}).get('samples'),
                            note='Association of the trace with the capture is user supplied unless its origin names a session page.'))
    return dict(inputs=entries, method=METHOD)
