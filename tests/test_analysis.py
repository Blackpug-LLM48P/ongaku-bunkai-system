import hashlib
import json
import threading
import zipfile

import numpy as np
import pytest
import soundfile as sf

from ongaku.analysis import Cancelled, Config, analyze, inspect_file
from ongaku.evidence import export_pack, handoff, parse_request, request_example


@pytest.fixture
def make_audio(tmp_path):
    def make(samples, sr=22050, name="test.wav"):
        p = tmp_path / name
        sf.write(p, samples, sr, subtype="FLOAT")
        return p
    return make


def sine(seconds=2, sr=22050, freq=440, amplitude=.5):
    return amplitude * np.sin(2*np.pi*freq*np.arange(round(seconds*sr))/sr)


def test_sine_levels_spectrum_and_input_unchanged(make_audio):
    p = make_audio(sine())
    before = hashlib.sha256(p.read_bytes()).hexdigest()
    e = analyze(p, Config(segment_sec=1)).evidence
    assert e["summary"]["rms_dbfs"] == pytest.approx(-9.0309, abs=.01)
    assert e["summary"]["sample_peak_dbfs"] == pytest.approx(-6.0206, abs=.01)
    assert e["summary"]["crest_factor_db"] == pytest.approx(3.0103, abs=.01)
    assert e["segments"][0]["spectral_centroid_hz"] == pytest.approx(440, abs=15)
    assert e["source"]["sha256"] == before == hashlib.sha256(p.read_bytes()).hexdigest()
    assert e["source"]["name"] == "test.wav"
    assert str(p.parent) not in json.dumps(e)


def test_silence_is_not_breath_count(make_audio):
    e = analyze(make_audio(np.zeros(22050*10))).evidence
    assert e["summary"]["rms_dbfs"] is None
    assert e["summary"]["sample_peak_dbfs"] is None
    assert e["tempo"]["bpm"] is None
    assert e["segments"][0]["spectral_status"] == "no_signal"
    assert e["segments"][0]["spectral_centroid_hz"] is None
    assert e["segments"][0]["low_energy_fraction"] == 1
    assert "breath_count" in e["not_analyzed"]
    assert "breath_count" not in e["segments"][0]
    assert "NaN" not in json.dumps(e, allow_nan=False)


def test_antiphase_stereo_does_not_cancel(make_audio):
    x = sine()
    e = analyze(make_audio(np.column_stack((x, -x)))).evidence
    assert e["summary"]["rms_dbfs"] == pytest.approx(-9.0309, abs=.01)
    assert e["segments"][0]["spectral_centroid_hz"] == pytest.approx(440, abs=15)
    assert len(e["summary"]["rms_per_channel_dbfs"]) == 2


def test_absolute_time_and_tail_coverage(make_audio):
    p = make_audio(sine(4))
    e = analyze(p, Config(.7, 3.9, 1)).evidence
    rows = e["segments"]
    assert rows[0]["start_sec"] == pytest.approx(.7)
    assert rows[-1]["end_sec"] == pytest.approx(3.9)
    assert sum(r["end_frame_exclusive"]-r["start_frame"] for r in rows) == round(3.2*22050)
    assert all(a["end_frame_exclusive"] == b["start_frame"] for a, b in zip(rows, rows[1:]))


def test_spectral_resample_level_original(make_audio):
    p = make_audio(sine(2, sr=48000), sr=48000)
    e = analyze(p).evidence
    assert e["method"]["analysis_sample_rate_hz"] == 22050
    assert e["source"]["sample_rate_hz"] == 48000
    assert e["summary"]["rms_dbfs"] == pytest.approx(-9.0309, abs=.01)
    assert e["segments"][0]["spectral_centroid_hz"] == pytest.approx(440, abs=15)


def test_constant_tone_has_no_tempo(make_audio):
    assert analyze(make_audio(sine(12))).evidence["tempo"]["bpm"] is None


def test_click_pulse_bpm_is_estimate(make_audio):
    sr = 22050
    y = np.zeros(sr*16)
    rng = np.random.default_rng(42)
    pulse = .7*rng.uniform(-1, 1, round(sr*.05))*np.hanning(round(sr*.05))
    for i in np.arange(.5, 15.5, .5):
        start = round(i*sr)
        y[start:start+len(pulse)] += pulse
    tempo = analyze(make_audio(y)).evidence["tempo"]
    assert tempo["status"] == "estimated"
    assert tempo["bpm"] == pytest.approx(120, abs=5)
    assert tempo["score_is_probability"] is False


def test_peak_outside_selection_not_reported(make_audio):
    y = np.concatenate((sine(1, amplitude=.9), sine(1, amplitude=.1)))
    e = analyze(make_audio(y), Config(1, 2)).evidence
    assert e["summary"]["sample_peak_dbfs"] == pytest.approx(-20, abs=.02)


@pytest.mark.parametrize("config", [Config(-1, 1), Config(1, .5), Config(0, 100),
                                   Config(0, 1, .1), Config(float("nan")), Config(0, float("inf")),
                                   Config(True, 1), Config(0, .001)])
def test_bad_ranges_rejected(make_audio, config):
    with pytest.raises(ValueError):
        analyze(make_audio(sine()), config)


def test_cancel_is_safe(make_audio):
    p = make_audio(sine())
    original = p.read_bytes()
    event = threading.Event()
    event.set()
    with pytest.raises(Cancelled):
        analyze(p, cancel=event)
    assert p.read_bytes() == original


def test_nan_rejected(make_audio):
    y = sine()
    y[100] = np.nan
    with pytest.raises(ValueError, match="NaN"):
        analyze(make_audio(y))


def test_multichannel_rejected(make_audio):
    with pytest.raises(ValueError, match="ステレオ"):
        inspect_file(make_audio(np.zeros((22050, 4))))


def test_low_samplerate_has_unavailable_high_band(make_audio):
    e = analyze(make_audio(sine(sr=8000), sr=8000)).evidence
    assert e["segments"][0]["band_power_percent"]["6000_nyquist_hz"] is None


def test_very_short_segment_has_no_fabricated_spectrum(make_audio):
    e = analyze(make_audio(sine(.06))).evidence
    assert e["segments"][0]["spectral_status"] == "not_measured"
    assert e["segments"][0]["spectral_centroid_hz"] is None


def test_export_and_manifest_and_no_recipe(make_audio, tmp_path):
    result = analyze(make_audio(sine(), name="日本語の音源.wav"))
    folder, archive = export_pack(result, tmp_path, "この区間を説明して")
    folder2, archive2 = export_pack(result, tmp_path)
    assert folder != folder2 and archive != archive2
    assert archive.stat().st_mode & 0o077 == 0
    assert not (folder/"INCOMPLETE.txt").exists()
    e = json.loads((folder/"analysis.json").read_text(encoding="utf-8"))
    assert e == result.evidence
    manifest = json.loads((folder/"manifest.json").read_text())
    for item in manifest["files"]:
        data = (folder/item["name"]).read_bytes()
        assert item["sha256"] == hashlib.sha256(data).hexdigest()
        assert item["size_bytes"] == len(data)
    with zipfile.ZipFile(archive) as z:
        assert "analysis.json" in z.namelist()
        assert "manifest.json" in z.namelist()
        assert not any(n.endswith(".wav") for n in z.namelist())
        assert not any("recipe" in n for n in z.namelist())
    assert "この文章だけでは解析データは渡りません" in handoff(e)
    assert "カルボナーラ" not in (folder/"GPT_HANDOFF.md").read_text(encoding="utf-8")


def test_reanalysis_roundtrip(make_audio):
    e = analyze(make_audio(sine(3))).evidence
    obj = request_example(e)
    obj.update(start_sec=1, end_sec=2, segment_sec=.5)
    config, question = parse_request(json.dumps(obj), e)
    assert config == Config(1, 2, .5)
    assert isinstance(question, str)


@pytest.mark.parametrize("mutation", [
    {"source_sha256": "not-this-audio"}, {"start_sec": -1}, {"end_sec": None},
    {"start_sec": float("nan")}, {"command": "delete everything"}, {"question": 123},
    {"segment_sec": True}, {"question": "a"*2001}, {"path": "/tmp/anything"}])
def test_reanalysis_rejects_unsafe_or_invalid_data(make_audio, mutation):
    e = analyze(make_audio(sine())).evidence
    obj = request_example(e)
    obj.update(mutation)
    with pytest.raises(ValueError):
        parse_request(json.dumps(obj), e)


@pytest.mark.parametrize("format,suffix", [("FLAC", ".flac"), ("MP3", ".mp3"), ("OGG", ".ogg"), ("AIFF", ".aiff")])
def test_compressed_and_aiff_decode(tmp_path, format, suffix):
    if format not in sf.available_formats():
        pytest.skip(f"libsndfile has no {format} support")
    p = tmp_path/("音源"+suffix)
    sf.write(p, sine(), 22050, format=format)
    e = analyze(p).evidence
    assert e["source"]["duration_sec"] > 1.9
    assert e["summary"]["rms_dbfs"] is not None
