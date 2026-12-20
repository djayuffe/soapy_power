"""Generic spacecraft bus models (web/satmodel.json) rendered as SVG for icons and reports.

The same data and geometry drive web/satmodel.js (canvas and Plotly); tests compare both implementations.
Models are nominal shapes picked from the catalog name or NORAD number; they are never the actual spacecraft.
"""

import functools
import json
import math
import re
from pathlib import Path

DATA = Path(__file__).with_name('web') / 'satmodel.json'
FACES = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
NORMALS = [[0, 0, -1], [0, 0, 1], [0, -1, 0], [0, 1, 0], [-1, 0, 0], [1, 0, 0]]


@functools.lru_cache(maxsize=1)
def data():
    return json.loads(DATA.read_text(encoding='utf-8'))


def _norm(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


LIGHT = _norm([0.4, -0.5, 0.75])


def classify(norad, name='', model=None):
    model = model or data()
    text = str(name or '').upper()
    for rule in model['rules']:
        if int(norad) in rule.get('norad', []):
            return rule['class']
        if rule.get('name') and text and re.search(rule['name'], text):
            return rule['class']
    return model['default']


def view_basis(yaw, pitch):
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)

    def tilt(v):
        return [v[0], v[1] * cp - v[2] * sp, v[1] * sp + v[2] * cp]

    return [tilt([cy, sy, 0]), tilt([-sy, cy, 0]), tilt([0, 0, 1])]


def shade(hex_color, k):
    n = int(hex_color[1:], 16)
    f = max(0.25, min(1.1, k))
    return '#' + ''.join('%02x' % max(0, min(255, round(c * f))) for c in ((n >> 16) & 255, (n >> 8) & 255, n & 255))


def polygons(cls, yaw=0.7, pitch=0.45, model=None):
    model = model or data()
    basis = view_basis(yaw, pitch)
    polys, extent = [], 1e-6
    for part in model['classes'][cls]['parts']:
        verts = []
        for i in range(8):
            local = [
                part['c'][0] + (1 if i & 1 else -1) * part['s'][0] / 2,
                part['c'][1] + (1 if i & 2 else -1) * part['s'][1] / 2,
                part['c'][2] + (1 if i & 4 else -1) * part['s'][2] / 2,
            ]
            verts.append([sum(basis[b][a] * local[b] for b in range(3)) for a in range(3)])
            extent = max(extent, abs(verts[-1][0]), abs(verts[-1][2]))
        for n, face in enumerate(FACES):
            nv = [sum(basis[b][a] * NORMALS[n][b] for b in range(3)) for a in range(3)]
            if nv[1] > 0:
                continue
            pts = [verts[v] for v in face]
            polys.append(
                dict(
                    pts=pts,
                    depth=sum(p[1] for p in pts) / 4,
                    light=0.45 + 0.55 * max(0.0, sum(nv[a] * LIGHT[a] for a in range(3))),
                    material=part['m'],
                )
            )
    polys.sort(key=lambda p: -p['depth'])
    return polys, extent


def svg(norad, name='', yaw=0.7, pitch=0.45, width=128, height=96, caption=True):
    model = data()
    cls = classify(norad, name, model)
    polys, extent = polygons(cls, yaw, pitch, model)
    scale = min(width, height) * 0.4 / extent
    shapes = []
    for p in polys:
        pts = ' '.join('%.2f,%.2f' % (width / 2 + v[0] * scale, height * 0.46 - v[2] * scale) for v in p['pts'])
        fill = shade(model['materials'].get(p['material'], '#b9c3ce'), p['light'])
        shapes.append('<polygon points="%s" fill="%s" stroke="#0a121d" stroke-opacity=".55" stroke-width=".6"/>' % (pts, fill))
    label = model['classes'][cls]['label']
    text = (
        '<text x="%d" y="%d" fill="#dcebf2" font-family="sans-serif" font-size="9" text-anchor="middle">NORAD %d</text>'
        % (width // 2, height - 4, norad)
        if caption
        else ''
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img">'
        '<title>NORAD %d — generic %s model, not the actual spacecraft</title>'
        '<rect width="%d" height="%d" rx="10" fill="#142332"/>%s%s</svg>'
    ) % (width, height, width, height, norad, label.replace('&', '&amp;'), width, height, ''.join(shapes), text)


def draw_inset(ax, norad, name='', yaw=0.7, pitch=0.45):
    """Draw the generic model into a matplotlib axes (used by the orbit reports)."""
    from matplotlib.collections import PolyCollection

    model = data()
    cls = classify(norad, name, model)
    polys, extent = polygons(cls, yaw, pitch, model)
    shapes = [[(v[0], v[2]) for v in p['pts']] for p in polys]
    colors = [shade(model['materials'].get(p['material'], '#b9c3ce'), p['light']) for p in polys]
    ax.add_collection(PolyCollection(shapes, facecolors=colors, edgecolors='#0a121d', linewidths=0.4))
    pad = extent * 1.08
    ax.set_xlim(-pad, pad)
    ax.set_ylim(-pad, pad)
    ax.set_aspect('equal')
    ax.set_axis_off()
    ax.set_title(model['classes'][cls]['label'] + ' · generic model', fontsize=7)
    return cls
