"""Regression controls for same-data evidence, missing observations and geometry."""

import json
from pathlib import Path
import sys

import numpy as np
import pytest
from soapypower import doppler_evidence as de


def trace(i, *, frequency=437e6, gain=20, times=None):
    t = np.arange(0.0, 50.0, 10.0) if times is None else np.asarray(times, float)
    return dict(
        hop=0,
        step_hz=10.0,
        receiver_state={'gain': gain},
        points=(t, frequency - 2 * t),
        f_median_hz=frequency - 40,
        rate_peak_hz_s=-2.0,
        kind='doppler',
    )


def test_outage_and_extrapolation_are_missing_but_actual_samples_survive():
    q = de.bounded_interpolate([0, 10, 20, 200, 210], [0, 10, 20, 200, 210], [-1, 0, 15, 100, 200, 211])
    np.testing.assert_allclose(q, [np.nan, 0, 15, np.nan, 200, np.nan], equal_nan=True)
    assert float(de.bounded_interpolate([0, 10], [3, 5], 5)) == 4
    for times in ([0, 0], [1, 0], [0, np.nan]):
        with pytest.raises(ValueError):
            de.bounded_interpolate(times, [1, 2], [0])


def test_common_motion_requires_state_distinct_carriers_and_shared_looks():
    for items in (
        [trace(0), trace(1, frequency=437e6 + 100), trace(2, frequency=437e6 + 200, gain=40)],
        [trace(i) for i in range(3)],
        [trace(i, frequency=437e6 + 100 * i, times=np.arange(0, 50, 10) + i * 0.1) for i in range(3)],
    ):
        assert not any(t['kind'] == 'common-mode drift' for t in de.common_motion(items))
    items = [trace(i, frequency=437e6 + 100 * i) for i in range(3)]
    de.common_motion(items)
    assert all(t['kind'] == 'common-mode drift' and t['shape_kind'] == 'doppler' for t in items)
    de.common_motion(items)
    assert all(t['common_motion_partners'] == 2 for t in items)


def test_stable_peers_do_not_turn_a_slow_drift_into_common_motion():
    items = [trace(i, frequency=437e6 + 100 * i) for i in range(3)]
    for t in items[1:]:
        t.update(kind='stable', rate_peak_hz_s=0)
    items[0]['rate_peak_hz_s'] = 0.1
    assert de.common_motion(items)[0]['kind'] == 'doppler'


def test_support_requires_distinct_samples_and_controls_report_opportunity():
    q = trace(0)
    t, f = q['points']
    assert de.match_trace(t, f, [q], 10)['matched']
    assert not de.match_trace([0] * 5, [f[0]] * 5, [q], 10)['matched']
    shifted = de.match_trace(t, f, [q], 10, 300)
    assert not shifted['matched'] and not shifted['temporal_opportunity']
    wrong = de.match_trace(t, f + 25, [q], 1)
    assert wrong['temporal_opportunity'] and not wrong['matched']


def test_finite_residual_dof_and_no_difference_across_missing_residuals():
    s = de.residual_summary([1, np.nan, 3, 4], 2)
    assert s['residual_points'] == 3 and s['residual_scale_hz'] == pytest.approx(np.sqrt(26))
    assert s['durbin_watson'] == pytest.approx(1 / 26)
    assert de.residual_summary([1], 1)['residual_scale_hz'] is None


@pytest.mark.parametrize(
    'points,tier', [(0, 'metadata only'), (3, 'insufficient trace'), (4, 'limited sampling'), (8, 'resolved trace')]
)
def test_trace_tiers_are_sample_quality_not_identity(points, tier):
    assert de.trace_tier(points, 5, 0.3) == tier


def test_below_horizon_geometry_is_flagged_and_fits_both_views():
    s = de.geometry_summary([np.nan, 15, -16.882, -1])
    assert s['below_horizon_prediction_points'] == 2 and s['geometry_warning']
    assert de.elevation_limits([15, -16.882])[0] < -16.882
    assert de.elevation_limits([15, -16.882], polar=True)[1] > 106.882
    assert de.geometry_summary([None])['minimum_predicted_elevation_deg'] is None


def test_assessment_retains_points_and_historical_label():
    q = trace(0)
    t, f = q['points']
    p = dict(t=t, f=f, f_model=f - 1, el=np.array([-5, 0, 5, 10, 15]))
    c = dict(confidence='strong', _points=p, _fitctx={'free': 2})
    before = f.copy()
    s = de.assess_candidate(c, [q], 10)
    assert s['historical_confidence_label'] == 'strong' and s['geometry_warning']
    assert s['evidence_tier'] == 'limited sampling' and s['raw_corroboration']['matched']
    assert len(s['time_shift_controls']) == 4
    np.testing.assert_array_equal(f, before)
    assert de.assess_candidate({'_points': {'t': t, 'f': f}}, [q], 10)['residual_scale_hz'] is None


def test_sample_time_is_not_host_read_bounds_and_json_preserves_missing():
    r = dict(samples=143360, time_start=0, time_stop=0.000340, metadata={'sample_rate_hz': 28e6})
    assert de.sample_duration(r) == pytest.approx(0.00512)
    assert de.sample_duration(dict(r, samples=True)) is None
    assert de.sample_duration(dict(r, samples=1.5)) is None
    assert (
        json.dumps(de.json_ready({'x': np.array([np.nan, np.inf, 1]), 'b': np.bool_(True)}), allow_nan=False)
        == '{"x": [null, null, 1.0], "b": true}'
    )


def test_native_scurve_improvement_uses_selected_fit_rss():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
    import analyze_superscan as an

    t = np.linspace(0, 600, 61)
    f = 437e6 - 6000 * np.tanh((t - 300) / 30)
    q = an.classify({'t': t, 'f': f, 'p': np.ones(len(t))}, 100, 0)
    assert q['model'] == 's-curve' and q['improvement'] > 0.999


def test_native_post_pipeline_publishes_evidence_geometry_and_control_exports(tmp_path, monkeypatch):
    import csv

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
    import doppler_post as dp

    q = trace(0)
    t, f = q['points']
    model = f - 1
    model[0] = np.nan
    points = dict(
        t=t,
        f=f,
        f_model=model,
        resid_drift=f - model,
        az=np.arange(5.0),
        el=np.array([-5, 0, 5, 10, 15.0]),
        level=np.ones(5),
        mask=np.zeros(5),
        rng=np.ones(5) * 1e6,
        rr=np.ones(5),
        doppler=np.ones(5),
        rate_pred=np.ones(5),
    )
    c = dict(
        norad=1,
        name='Fixture',
        kind='track',
        historical_confidence_label='strong',
        f_ref_hz=437e6,
        _points=points,
        _fitctx={'free': 2},
    )
    monkeypatch.setattr(dp, 'fast_tracks', lambda a: [])
    monkeypatch.setattr(dp, 'extremes', lambda a: [])
    monkeypatch.setattr(dp, 'analyse_candidate', lambda a, item: (c, None))
    A = dict(
        t_ref=0.0,
        timing={'span_s': 40.0},
        info={'step_hz': 10.0},
        bands=[{'tracks': [q]}],
        _orbit={},
        id={'available': True, 'ids': [dict(kind='track', confidence='strong')]},
    )
    res = dp.run(A)
    item = res['candidates'][0]
    assert item['raw_corroboration']['matched'] and item['residual_points'] == 4
    assert item['below_horizon_prediction_points'] == 1 and item['geometry_warning']
    assert 'confidence' not in item and item['evidence_tier'] == 'limited sampling'
    json.dumps(de.json_ready(dp.public(res)), allow_nan=False)
    dp.write_csvs(A, res, tmp_path, 'fixture')
    with (tmp_path / 'fixture_doppler_candidates.csv').open(encoding='utf-8') as stream:
        row = next(csv.DictReader(stream))
        assert row['historical_confidence_label'] == 'strong' and 'confidence' not in row
    with (tmp_path / 'fixture_doppler_controls.csv').open(encoding='utf-8') as stream:
        assert len(list(csv.DictReader(stream))) == 4
