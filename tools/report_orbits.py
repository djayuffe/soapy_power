"""Acquisition-time orbital context for 3D reports; never substitutes live TLEs."""
import csv
import json
from pathlib import Path

import numpy as np


def generate(session, waterfall, output, reference=None):
    from report_bundle import verify
    import satdb as sd
    from soapypower.satellites import observer, transmitters
    output=Path(output)
    own=Path(session)/'reference'
    chosen=own if own.exists() else Path(reference) if reference else None
    result=dict(status='unavailable',scope='SGP4 predictions, not measured antenna pointing or satellite identity',
                reference='session frozen reference' if own.exists() else 'explicit archived reference' if chosen else None,
                variants={},max_tracks=64,max_transmitters_per_track=4)
    if chosen is not None and (chosen/'unavailable.json').is_file() and not (chosen/'bundle-manifest.json').is_file():
        marker=json.loads((chosen/'unavailable.json').read_text(encoding='utf-8'))
        if marker.get('status')!='unavailable':raise ValueError('Invalid reference availability marker')
        chosen=None;result['reason']='The recording explicitly marked its orbital reference unavailable; no substitute was used.'
    if chosen is None:
        result.setdefault('reason','No frozen reference. Supply --reference with a verified archived reference bundle; current cache is never substituted.')
    else:
        # A present but broken frozen reference fails publication, rather than falling back.
        verify(chosen)
        qth=observer(sd,chosen/'qth.json')
        horizon=sd.horizon_module().public(qth)      # frozen with the reference; profile and summary only
        result['mask']=horizon
        from soapypower.antenna import from_qth, Model, digest
        profile=from_qth(qth)
        sidecar=Path(session)/'antenna-reference.json'
        if sidecar.is_file():
            frozen=json.loads(sidecar.read_text(encoding='utf-8'))
            profile=frozen.get('profile') if frozen.get('active') is True else None
            if profile and digest(profile)!=frozen.get('sha256'):
                raise ValueError('Frozen antenna profile digest mismatch')
        model=Model(profile) if profile else None
        if profile:
            result['antenna_model']=dict(profile=profile,sha256=digest(profile),reference='frozen observer')
        db=transmitters(sd,chosen/'satdb')
        result['reference_bundle']=str(chosen.resolve().name)
        for variant in ('features-on','features-off'):
            data=waterfall.get(variant)
            if not data:continue
            origin=data.get('time_origin_unix');duration=data.get('duration_s')
            if not isinstance(origin,(int,float)) or not isinstance(duration,(int,float)) or not np.isfinite([origin,duration]).all() or duration<=0:
                result['variants'][variant]=dict(status='unavailable',reason='No timezone-qualified acquisition time anchor',tracks=[])
                continue
            candidates=dict(list(db.items())[:4096])
            predictions=sd.predict(candidates,qth,origin,origin+duration,
                [dict(lo_hz=waterfall['start_mhz']*1e6,hi_hz=waterfall['stop_mhz']*1e6)],
                step=max(5,duration/720))
            tracks=[]
            for item in predictions[:64]:
                times=np.asarray(item['t']);el=np.asarray(item['el']);az=np.asarray(item['az']);rr=np.asarray(item['rr'])
                mask=np.asarray(item['mask'],dtype=float) if 'mask' in item else sd.mask_deg(qth,az)
                keep=(times>=origin)&(times<=origin+duration)&np.isfinite(el)&np.isfinite(az)&np.isfinite(rr)&np.isfinite(mask)
                if keep.sum()<2:continue
                tracks.append(dict(norad=item['norad'],name=item['name'],times_s=(times[keep]-origin).round(3).tolist(),
                    az_deg=az[keep].round(4).tolist(),el_deg=el[keep].round(4).tolist(),mask_deg=mask[keep].round(3).tolist(),
                    range_rate_m_s=rr[keep].round(3).tolist(),max_el_deg=item['max_el'],tle_epoch_utc=item.get('tle_epoch_utc'),
                    transmitters=[dict(f_hz=tx['f_hz'],mode=tx.get('mode','')) for tx in item['transmitters'][:4]]))
            if model:
                for track in tracks:
                    track['antenna_estimates']=[dict(frequency_hz=tx['f_hz'],polarization=profile['tx_polarization'],
                        points=model.track(track['az_deg'],track['el_deg'],tx['f_hz'])) for tx in track['transmitters']]
            result['variants'][variant]=dict(status='ready',time_origin_unix=origin,duration_s=duration,
                elevation_mask_deg=qth.get('min_elevation_deg',0),horizon=horizon,tracks=tracks,
                truncated=len(db)>4096 or len(predictions)>64,
                scope='All qualified tracks exported; figures label at most eight tracks')
        result['status']='ready' if any(v['status']=='ready' for v in result['variants'].values()) else 'unavailable'
        if result['status']!='ready':result['reason']='No qualified recording-time anchors in the waterfall cache'
    (output/'orbital-context.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n', encoding='utf-8')
    with (output/'orbital-az-el.csv').open('w',newline='',encoding='utf-8') as stream:
        writer=csv.writer(stream);writer.writerow(['variant','norad','name','elapsed_s','az_deg','el_deg','range_rate_m_s','mask_deg','above_mask'])
        for variant,data in result['variants'].items():
            for track in data['tracks']:
                masks=track.get('mask_deg') or [data.get('elevation_mask_deg',0)]*len(track['times_s'])
                for row in zip(track['times_s'],track['az_deg'],track['el_deg'],track['range_rate_m_s'],masks):
                    writer.writerow([variant,track['norad'],track['name'],*row,int(row[2]>=row[4])])
    with (output/'orbital-antenna.csv').open('w',newline='',encoding='utf-8') as stream:
        writer=csv.writer(stream);writer.writerow(['variant','norad','elapsed_s','az_deg','el_deg','frequency_hz','effective_gain_dbi','net_gain_dbi','gt_db_k','available','reason','profile_sha256'])
        for variant,data in result['variants'].items():
            for track in data.get('tracks',[]):
                for estimate in track.get('antenna_estimates',[]):
                    for time,az,el,response in zip(track['times_s'],track['az_deg'],track['el_deg'],estimate['points']):
                        writer.writerow([variant,track['norad'],time,az,el,estimate['frequency_hz'],response['effective_gain_dbi'],response['net_gain_dbi'],response.get('gt_db_k'),response['available'],response['reason'],response['profile_sha256']])
    plot(result,output)
    if result.get('antenna_model'):
        from soapypower.antenna import figure
        figure(result['antenna_model']['profile'],output)
    return result


def sky_coordinates(az_deg, el_deg):
    """Unit sightline in local east/north/up; azimuth is clockwise from north.

    This encodes direction only, never satellite range or orbital altitude.
    """
    az, el = np.deg2rad(az_deg), np.deg2rad(el_deg)
    return np.cos(el) * np.sin(az), np.cos(el) * np.cos(az), np.sin(el)


def track_mask(track, data):
    """Per-sample effective mask (deg); scalar floor for contexts written before azimuth masks existed."""
    n = len(track.get('times_s', []))
    values = track.get('mask_deg')
    if isinstance(values, list) and len(values) == n:
        return np.asarray(values, dtype=float)
    return np.full(n, float(data.get('elevation_mask_deg', 0)))


def horizon_profile(data):
    """(az 0..360 inclusive, effective mask) when an azimuth profile was applied, else None."""
    h = data.get('horizon') or {}
    el = h.get('el_deg')
    if h.get('state') != 'active' or not isinstance(el, list) or len(el) != 360:
        return None
    floor = float(h.get('min_elevation_deg', data.get('elevation_mask_deg', 0)))
    profile = np.maximum(floor, np.asarray(el + el[:1], dtype=float))
    return np.arange(361, dtype=float), profile


def mask_text(data):
    h = data.get('horizon') or {}
    floor = float(data.get('elevation_mask_deg', 0))
    if h.get('state') == 'active':
        x = h.get('summary', {})
        return (f"Mask: {h.get('label', 'horizon profile')} with {floor:g}° floor · max {x.get('max_el_deg', 0):.1f}° at "
                f"{x.get('max_az_deg', 0)}° · open sky {100 * x.get('open_sky_fraction', 1):.0f}%")
    if h.get('state') == 'stale':
        return f'Elevation mask {floor:g}° (stored horizon belongs to another position; not applied)'
    return f'Elevation mask {floor:g}° (flat; no horizon profile published)'


def display_tracks(data, limit=8):
    """Select by visible peak elevation and keep masked intervals as gaps."""
    selected = []
    for track in data.get('tracks', []):
        t, az, el = (np.asarray(track[k], dtype=float) for k in ('times_s', 'az_deg', 'el_deg'))
        if t.ndim != 1 or t.shape != az.shape or t.shape != el.shape:
            raise ValueError('Orbital track arrays must be aligned one-dimensional samples')
        mask = track_mask(track, data)
        visible = np.isfinite(t) & np.isfinite(az) & np.isfinite(el) & (el >= mask) & (el >= 0) & (el <= 90)
        if not visible.any():
            continue
        peak = int(np.argmax(np.where(visible, el, -np.inf)))
        selected.append((track, t, az, el, visible, peak))
    return sorted(selected, key=lambda row: (-row[3][row[5]], str(row[0].get('norad', ''))))[:limit]


def plot(context, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    from datetime import datetime, timezone
    import textwrap

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    ink, muted, grid = '#24394b', '#566c7e', '#dbe3e9'
    terrain, ridge = '#cdb98f', '#8a6d3b'
    rendered = False
    for variant, data in context['variants'].items():
        rows = display_tracks(data)
        if not rows:
            continue
        rendered = True
        profile = horizon_profile(data)
        with plt.rc_context({'figure.facecolor': 'white', 'axes.facecolor': 'white',
                             'text.color': ink, 'axes.labelcolor': ink, 'xtick.color': muted,
                             'ytick.color': muted, 'font.size': 10, 'axes.titleweight': 'bold'}):
            fig = plt.figure(figsize=(19, 12))
            sky = fig.add_axes([.035, .425, .29, .40], projection='polar')
            dome = fig.add_axes([.365, .39, .35, .46], projection='3d')
            timeline = fig.add_axes([.775, .645, .20, .185])
            skyline = fig.add_axes([.775, .435, .20, .135])
            sky.set_theta_zero_location('N'); sky.set_theta_direction(-1)
            sky.set_ylim(90, 0); sky.set_yticks([0, 30, 60, 90])
            sky.set_yticklabels(['0°', '30°', '60°', '90°'])
            sky.set_xticks(np.deg2rad(np.arange(0, 360, 45)))
            sky.set_xticklabels(['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'])
            sky.grid(color=grid); sky.spines['polar'].set_color(grid)
            sky.set_title('POLAR SKY VIEW', pad=24, fontsize=11)
            angle = np.linspace(0, 2*np.pi, 181)
            for elevation in (0, 30, 60):
                x, y, z = sky_coordinates(np.rad2deg(angle), np.full_like(angle, elevation))
                dome.plot(x, y, z, color=grid, lw=.7)
            for azimuth in range(0, 360, 45):
                x, y, z = sky_coordinates(np.full(46, azimuth), np.linspace(0, 90, 46))
                dome.plot(x, y, z, color=grid, lw=.7)
            mask = float(data.get('elevation_mask_deg', 0))
            if profile is not None:
                # Terrain silhouette: the sky hidden between the geometric horizon and the effective mask.
                az_p, el_p = profile
                theta = np.deg2rad(az_p)
                sky.fill_between(theta, el_p, 0, color=terrain, alpha=.45, lw=0, zorder=1)
                sky.plot(theta, el_p, color=ridge, lw=1.2, zorder=2)
                x0, y0, z0 = sky_coordinates(az_p, np.zeros_like(az_p))
                x1, y1, z1 = sky_coordinates(az_p, el_p)
                skirt = [[(x0[i], y0[i], z0[i]), (x0[i+1], y0[i+1], z0[i+1]), (x1[i+1], y1[i+1], z1[i+1]), (x1[i], y1[i], z1[i])]
                         for i in range(360) if max(el_p[i], el_p[i+1]) > .05]
                if skirt:
                    dome.add_collection3d(Poly3DCollection(skirt, facecolors=terrain, edgecolors='none', alpha=.55))
                dome.plot(x1, y1, z1, color=ridge, lw=1.2)
                skyline.fill_between(az_p, el_p, 0, color=terrain, alpha=.55, lw=0)
                skyline.plot(az_p, el_p, color=ridge, lw=1.1)
            elif 0 < mask < 90:
                sky.plot(angle, np.full_like(angle, mask), color=muted, ls='--', lw=1)
                dome.plot(*sky_coordinates(np.rad2deg(angle), np.full_like(angle, mask)), color=muted, ls='--', lw=1)
                skyline.axhspan(0, mask, color=terrain, alpha=.35, lw=0)
            dome.scatter([0], [0], [0], s=28, c=ink, marker='+')
            dome.text(0, 0, -.12, 'Observer', ha='center', fontsize=8, color=muted)
            for label, x, y in [('N', 0, 1.12), ('E', 1.12, 0), ('S', 0, -1.12), ('W', -1.12, 0)]:
                dome.text(x, y, 0, label, ha='center', color=ink, weight='bold')
            dome.text(0, 0, 1.09, 'Zenith', ha='center', fontsize=9)
            dome.set(xlim=(-1.16, 1.16), ylim=(-1.16, 1.16), zlim=(-.14, 1.16))
            dome.set_box_aspect((1, 1, .62)); dome.view_init(elev=25, azim=135)
            dome.set_axis_off(); dome.set_title('LOCAL SKY DOME', pad=0, fontsize=11)
            duration = float(data.get('duration_s', 0))
            minutes = duration >= 180
            scale, unit = (60., 'min') if minutes else (1., 's')
            table = []
            colors = plt.get_cmap('tab10').colors
            top = 30.0
            for number, (track, t, az, el, visible, peak) in enumerate(rows, 1):
                color = colors[number-1]
                shown = lambda values: np.where(visible, values, np.nan)
                x, y, z = sky_coordinates(az, el)
                # ENU is continuous through North; do not cut 359° -> 0°.
                dome.plot(shown(x), shown(y), shown(z), color=color, lw=2.3, alpha=.95)
                sky.plot(np.deg2rad(az), shown(el), color=color, lw=2, zorder=4)
                timeline.plot(t/scale, shown(el), color=color, lw=1.8)
                masked = np.where(~visible & (el >= 0), el, np.nan)
                if np.isfinite(masked).any():
                    # Hidden by the mask: faint, so the eye reads the cut instead of a missing satellite.
                    sky.plot(np.deg2rad(az), masked, color=color, lw=.8, ls=':', alpha=.6, zorder=3)
                    timeline.plot(t/scale, masked, color=color, lw=.8, ls=':', alpha=.6)
                # Azimuth/elevation against the terrain profile; split at the 360°/0° seam.
                seam = np.r_[False, np.abs(np.diff(az)) > 180]
                az_line, el_line = np.where(seam, np.nan, az), el
                skyline.plot(az_line, np.where(visible, el_line, np.nan), color=color, lw=1.6)
                skyline.plot(az_line, np.where(~visible & (el >= 0), el_line, np.nan), color=color, lw=.7, ls=':', alpha=.6)
                top = max(top, float(np.nanmax(np.where(el >= 0, el, np.nan))))
                indices = np.flatnonzero(visible)
                first, last = indices[0], indices[-1]
                for index, marker, size in [(first, 'o', 24), (last, 's', 27)]:
                    sky.scatter(np.deg2rad(az[index]), el[index], s=size, marker=marker, color=color, zorder=5)
                    dome.scatter(x[index], y[index], z[index], s=size, marker=marker, color=color, depthshade=False)
                # Arrow only on a continuous visible interval; never bridges a mask gap.
                segments = np.flatnonzero(visible[:-1] & visible[1:] & (np.diff(t) > 0))
                if len(segments):
                    i = segments[len(segments)//2]
                    delta = np.array([x[i+1]-x[i], y[i+1]-y[i], z[i+1]-z[i]])
                    norm = np.linalg.norm(delta)
                    if norm > 1e-10:
                        dome.quiver(x[i], y[i], z[i], *(delta/norm), length=.10, color=color, arrow_length_ratio=.4, linewidth=1.5)
                timeline.scatter(t[peak]/scale, el[peak], c=[color], s=20, zorder=4)
                timeline.annotate(str(number), (t[peak]/scale, el[peak]), xytext=(4, 5), textcoords='offset points', color=color, fontsize=9, weight='bold')
                tx = track.get('transmitters', [])
                unique_hz = list(dict.fromkeys(item['f_hz'] for item in tx))
                frequencies = ', '.join(f'{hz/1e6:.3f}' for hz in unique_hz[:2]) or '—'
                if len(unique_hz) > 2: frequencies += ' …'
                table.append([str(number), textwrap.shorten(track['name'], width=28, placeholder='…'),
                              str(track['norad']), f'{el[peak]:.1f}°', f'{t[peak]/scale:.1f} {unit}',
                              f'{100*visible.mean():.0f}%', frequencies])
            timeline.set(xlim=(0, max(duration/scale, 1)), ylim=(0, 94),
                         xlabel=f'Elapsed time ({unit})', ylabel='Elevation (°)')
            timeline.set_yticks([0, 30, 60, 90]); timeline.grid(color=grid, lw=.7)
            timeline.spines[['top', 'right']].set_visible(False)
            timeline.set_title('ELEVATION OVER TIME', fontsize=11, pad=10)
            if profile is None and mask > 0: timeline.axhline(mask, color=muted, ls='--', lw=1)
            ceiling = float(np.max(profile[1])) if profile is not None else mask
            skyline.set(xlim=(0, 360), ylim=(0, min(92, max(10, ceiling * 1.4 + 3, top * 1.08))), ylabel='El (°)')
            skyline.set_xticks(range(0, 361, 90)); skyline.set_xticklabels(['N', 'E', 'S', 'W', 'N'])
            skyline.grid(color=grid, lw=.7); skyline.spines[['top', 'right']].set_visible(False)
            skyline.set_title('TRACKS AGAINST THE MASK (AZIMUTH)', fontsize=10, pad=6)
            origin = data.get('time_origin_unix')
            stamp = datetime.fromtimestamp(origin, timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC') if origin is not None else 'Unknown UTC origin'
            fig.text(.04, .955, 'Predicted satellite geometry', fontsize=25, weight='bold')
            fig.text(.04, .918, f'{variant}   /   {stamp}   /   {duration/60:.2f} min acquisition', fontsize=12, color=muted)
            fig.text(.04, .88, f'{len(rows)} highest visible peaks shown of {len(data.get("tracks", []))} exported tracks  •  {mask_text(data)}', fontsize=10, color=muted)
            fig.text(.04, .365, '● First visible sample    ■ Last visible sample    → Direction of travel    ┈ Hidden by the mask    '
                     + ('Shaded: sky hidden by terrain / profile    ' if profile is not None else '') + 'Numbers match the table', fontsize=10, color=muted)
            table_ax = fig.add_axes([.04, .115, .92, .22]); table_ax.set_axis_off()
            tab = table_ax.table(cellText=table, colLabels=['Track', 'Satellite', 'NORAD', 'Sampled peak', 'Peak elapsed', 'Above mask', 'Downlinks (MHz)'],
                                 colWidths=[.05, .26, .09, .12, .12, .11, .25], cellLoc='left', colLoc='left', bbox=[0, 0, 1, 1])
            tab.auto_set_font_size(False); tab.set_fontsize(10)
            for (r, c), cell in tab.get_celld().items():
                cell.set_edgecolor('white'); cell.set_linewidth(1)
                cell.set_facecolor('#eaf0f5' if r == 0 else '#f5f8fa' if r % 2 else 'white')
                cell.set_text_props(color=ink, weight='bold' if r == 0 else 'normal')
                if r > 0 and c == 0: cell.set_text_props(color=colors[r-1], weight='bold')
            fig.text(.04, .073, 'Geometry: unit east / north / up sightlines. Dome radius represents direction, not distance or orbital altitude.', fontsize=10, color=muted)
            fig.text(.04, .047, 'SGP4 predictions from an archived reference. Not measured antenna pointing, received-signal identity or proof of reception.', fontsize=10, color=muted)
            fig.text(.04, .023, 'Only acquisition-window samples are shown; peak values are sampled maxima, not full-pass culmination. The mask was frozen with the reference.', fontsize=9, color=muted)
            if table and str(table[0][2]).isdigit():
                from soapypower.satellite_model import draw_inset
                draw_inset(fig.add_axes([.80, .885, .16, .11]), int(table[0][2]), {str(t['norad']): t['name'] for t in data.get('tracks', [])}.get(table[0][2], table[0][1]))
            name = 'orbital-az-el-' + variant
            fig.savefig(output/(name+'.png'), dpi=200)
            fig.savefig(output/(name+'.pdf'))
            plt.close(fig)
    if not rendered:
        fig=plt.figure(figsize=(16,9),facecolor='white');fig.text(.08,.8,'Satellite azimuth / elevation context',fontsize=22,color=ink)
        note=context.get('reason') or 'No eligible above-mask satellite tracks in the acquisition window and RF range.'
        fig.text(.08,.62,textwrap.fill(note,90),fontsize=14,color=ink)
        masks=[mask_text(v) for v in context['variants'].values() if v.get('status')=='ready']
        if masks:fig.text(.08,.48,textwrap.fill(masks[0],100),fontsize=12,color=muted)
        fig.text(.08,.3,textwrap.fill(context['scope'],90),fontsize=12,color=ink)
        fig.savefig(output/'orbital-az-el-status.png',dpi=150);fig.savefig(output/'orbital-az-el-status.pdf');plt.close(fig)
