"""Read-only, block-bounded audio analysis. No model or network calls."""

from __future__ import annotations

import hashlib
import math
import platform
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from typing import Callable

import numpy as np
import scipy
import soundfile as sf
from scipy import signal

from . import __version__

MAX_SECONDS = 900.0
MAX_FILE_BYTES = 2 * 1024**3
ANALYSIS_SR = 22050
FFT_SIZE = 2048
HOP = 256
QUIET_DBFS = -50.0
NEAR_FS = 0.999
SUPPORTED_SUFFIXES = {".wav", ".wave", ".flac", ".ogg", ".mp3", ".aif", ".aiff"}


class Cancelled(Exception):
    """User cancelled; do not publish a partial analysis."""


@dataclass(frozen=True)
class Config:
    start_sec: float = 0.0
    end_sec: float | None = None
    segment_sec: float = 5.0


@dataclass
class Result:
    evidence: dict
    wave_times: np.ndarray
    wave_min: np.ndarray
    wave_max: np.ndarray
    spec_times: np.ndarray
    spec_freqs: np.ndarray
    spec_power: np.ndarray


def _check(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled("解析をキャンセルしました。")


def dbfs(amplitude: float) -> float | None:
    """20 log10(amplitude / 1.0); exact zero is null, never JSON -Infinity."""
    return float(20 * math.log10(amplitude)) if amplitude > 0 else None


def inspect_file(path: str | Path) -> dict:
    path = Path(path)
    if path.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise ValueError("対応形式は WAV / FLAC / MP3 / OGG / AIFF です。M4A・動画は未対応です。")
    if not path.is_file():
        raise ValueError("ローカルの音声ファイルを選んでください。")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("初版の入力上限は 2 GiB です。小さい音声ファイルを選んでください。")
    with sf.SoundFile(path, mode="r") as f:
        if not (1 <= f.channels <= 2):
            raise ValueError("初版はモノラル・ステレオのみ対応しています。")
        if not (8000 <= f.samplerate <= 192000):
            raise ValueError("対応サンプルレートは 8,000～192,000 Hz です。")
        if f.frames < 1:
            raise ValueError("音声サンプルがありません。")
        return {"name": path.name, "sample_rate_hz": f.samplerate,
                "channels": f.channels, "frames": f.frames,
                "duration_sec": f.frames / f.samplerate,
                "format": f.format, "subtype": f.subtype,
                "file_size_bytes": path.stat().st_size}


def validate_config(config: Config, info: dict) -> tuple[int, int]:
    values = [config.start_sec, config.segment_sec]
    if config.end_sec is not None:
        values.append(config.end_sec)
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not math.isfinite(v) for v in values):
        raise ValueError("時間は有限の数値で指定してください。")
    end = info["duration_sec"] if config.end_sec is None else config.end_sec
    if not (0 <= config.start_sec < end <= info["duration_sec"] + 1e-8):
        raise ValueError("開始 < 終了、かつ音源の長さ以内で指定してください。")
    if end - config.start_sec > MAX_SECONDS + 1e-8:
        raise ValueError("1回の解析は最大15分です。開始・終了時刻で区間を指定してください。")
    if not (0.5 <= config.segment_sec <= 30):
        raise ValueError("集計幅は 0.5～30 秒です。")
    start = round(config.start_sec * info["sample_rate_hz"])
    stop = min(info["frames"], round(end * info["sample_rate_hz"]))
    if stop - start < round(info["sample_rate_hz"] * 0.05):
        raise ValueError("解析区間は50ミリ秒以上必要です。")
    return start, stop


def _hash(path: Path, cancel: Event | None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            _check(cancel)
            digest.update(chunk)
    return digest.hexdigest()


def _tempo(times: np.ndarray, rms: np.ndarray) -> dict:
    base = {"status": "not_detected", "bpm": None,
            "method": "positive RMS-rise autocorrelation, interpolated at 50 Hz, 45–210 BPM",
            "periodicity_score": None, "score_is_probability": False,
            "alternatives_bpm": [],
            "caveat": "全ミックスの振幅周期の候補。拍・正解BPMではない。半分/倍の曖昧さがある。"}
    if len(rms) < 400 or times[-1] - times[0] < 8 or np.max(rms) < 1e-5:
        base["reason"] = "8秒以上の有効な信号が必要です。"
        return base
    grid = np.arange(times[0], times[-1], 0.02)
    env = np.interp(grid, times, rms)
    if np.std(env) / (np.mean(env) + 1e-12) < 0.025:
        base["reason"] = "振幅変化が小さく、周期を判定できません。"
        return base
    rises = np.maximum(np.diff(env), 0)
    peaks, _ = signal.find_peaks(rises, height=max(float(np.max(rises)) * 0.2, 1e-7), distance=8)
    if len(peaks) < 6:
        base["reason"] = "振幅上昇イベントが不足しています。"
        return base
    centered = rises - rises.mean()
    corr = signal.correlate(centered, centered, mode="full", method="fft")[len(centered)-1:]
    if corr[0] <= 1e-15:
        base["reason"] = "周期性を判定できません。"
        return base
    corr /= corr[0]
    first, last = math.ceil(3000 / 210), math.floor(3000 / 45)
    candidates, _ = signal.find_peaks(corr)
    candidates = candidates[(candidates >= first) & (candidates <= last)]
    if not len(candidates):
        base["reason"] = "探索範囲内に自己相関ピークがありません。"
        return base
    lag = int(candidates[np.argmax(corr[candidates])])
    score = float(corr[lag])
    if score < 0.2:
        base["reason"] = "周期性スコアが判定しきい値0.2未満です。"
        return base
    bpm = 3000 / lag
    base.update(status="estimated", bpm=round(bpm, 2), periodicity_score=round(score, 4),
                alternatives_bpm=[round(v, 2) for v in (bpm / 2, bpm * 2) if 30 <= v <= 300])
    return base


def analyze(path: str | Path, config: Config = Config(), *, cancel: Event | None = None,
            progress: Callable[[float, str], None] | None = None) -> Result:
    path = Path(path)
    info = inspect_file(path)
    start, stop = validate_config(config, info)
    initial_stat = path.stat()
    update = progress or (lambda percent, message: None)
    _check(cancel)
    update(0, "入力を確認・SHA-256を計算中")
    file_hash = _hash(path, cancel)
    sr, channels = info["sample_rate_hz"], info["channels"]
    analysis_sr = min(sr, ANALYSIS_SR)
    gcd = math.gcd(sr, analysis_sr)
    block_frames = round(config.segment_sec * sr)
    wave_bin = max(1, math.ceil((stop - start) / 2400))
    spectrum_plot_step = max(1, math.ceil((stop-start) / sr * analysis_sr / HOP / 1200))
    rows, wt, wmin, wmax, st, sp, energy_t, energy_r = [], [], [], [], [], [], [], []
    sum_squares = np.zeros(channels, dtype=np.float64)
    peaks_global = np.zeros(channels)
    near_count = np.zeros(channels, dtype=np.int64)
    total_frames = 0
    with sf.SoundFile(path, mode="r") as f:
        f.seek(start)
        cursor = start
        while cursor < stop:
            _check(cancel)
            count = min(block_frames, stop-cursor)
            samples = f.read(count, dtype="float32", always_2d=True)
            if len(samples) != count:
                raise ValueError("音声の途中で読み取りが終了しました。入力ファイルを確認してください。")
            if not np.all(np.isfinite(samples)):
                raise ValueError("入力にNaN/Infinityが含まれています。解析を中止しました。")
            squares = np.sum(samples.astype(np.float64)**2, axis=0)
            rms_ch = np.sqrt(squares / count)
            peak_ch = np.max(np.abs(samples), axis=0)
            near_ch = np.count_nonzero(np.abs(samples) >= NEAR_FS, axis=0)
            sum_squares += squares
            peaks_global = np.maximum(peaks_global, peak_ch)
            near_count += near_ch
            total_frames += count
            t0, t1 = cursor / sr, (cursor+count) / sr
            mix_rms = float(np.sqrt(np.mean(squares) / count))
            mix_peak = float(np.max(peak_ch))
            row = {"id": f"seg-{len(rows)+1:04d}", "status": "measured",
                   "start_sec": t0, "end_sec": t1, "start_frame": cursor, "end_frame_exclusive": cursor+count,
                   "rms_dbfs": dbfs(mix_rms), "sample_peak_dbfs": dbfs(mix_peak),
                   "crest_factor_db": dbfs(mix_peak / mix_rms) if mix_rms else None,
                   "near_full_scale_sample_count": int(near_ch.sum()),
                   "rms_per_channel_dbfs": [dbfs(float(v)) for v in rms_ch],
                   "spectral_centroid_hz": None, "spectral_rolloff_85_hz": None,
                   "spectral_status": "not_measured", "band_power_percent": None}
            quiet_n, quiet_total = 0, 0
            ebin = max(1, round(sr * .02))
            for i in range(0, count, ebin):
                e = samples[i:i+ebin]
                level = float(np.sqrt(np.mean(e.astype(np.float64)**2)))
                energy_t.append((cursor + i + len(e)/2) / sr)
                energy_r.append(level)
                quiet_n += len(e) if level < 10**(QUIET_DBFS/20) else 0
                quiet_total += len(e)
            row["low_energy_fraction"] = quiet_n / quiet_total
            for i in range(0, count, wave_bin):
                wave = samples[i:i+wave_bin]
                wt.append((cursor+i+len(wave)/2) / sr)
                wmin.append(wave.min(axis=0))
                wmax.append(wave.max(axis=0))
            x = signal.resample_poly(samples.T, analysis_sr//gcd, sr//gcd, axis=1) if sr != analysis_sr else samples.T
            row["zero_crossing_rate_per_sample"] = float(np.mean(np.diff(np.signbit(x), axis=1))) if x.shape[1] > 1 else None
            if x.shape[1] >= FFT_SIZE:
                freqs, times, z = signal.stft(x, fs=analysis_sr, window="hann", nperseg=FFT_SIZE,
                                            noverlap=FFT_SIZE-HOP, boundary=None, padded=False, axis=-1)
                power = np.mean(np.abs(z)**2, axis=0)
                average = power.mean(axis=1)
                amplitude = np.sqrt(average)
                if float(average.sum()) > 1e-18:
                    row["spectral_status"] = "measured"
                    row["spectral_centroid_hz"] = float(np.sum(freqs*amplitude) / amplitude.sum())
                    row["spectral_rolloff_85_hz"] = float(freqs[np.searchsorted(np.cumsum(average), average.sum()*.85)])
                    bands = [("20_60_hz", 20, 60), ("60_250_hz", 60, 250),
                             ("250_2000_hz", 250, 2000), ("2000_6000_hz", 2000, 6000),
                             ("6000_nyquist_hz", 6000, analysis_sr/2 + 1)]
                    denominator = float(average[freqs >= 20].sum())
                    row["band_power_percent"] = {
                        name: (float(100 * average[(freqs >= lo) & (freqs < hi)].sum()/denominator)
                               if denominator > 0 and np.any((freqs >= lo) & (freqs < hi)) else None)
                        for name, lo, hi in bands}
                else:
                    row["spectral_status"] = "no_signal"
                # Max-pool time bins for display; measurements above use every complete frame.
                for i in range(0, len(times), spectrum_plot_step):
                    j = min(i+spectrum_plot_step, len(times))
                    st.append(t0 + float(times[i:j].mean()))
                    sp.append(power[:, i:j].max(axis=1))
            rows.append(row)
            cursor += count
            update(5 + 90*(cursor-start)/(stop-start), f"解析中：{(cursor-start)/sr:.1f} / {(stop-start)/sr:.1f} 秒")
    _check(cancel)
    after_stat = path.stat()
    if (initial_stat.st_size, initial_stat.st_mtime_ns) != (after_stat.st_size, after_stat.st_mtime_ns):
        raise ValueError("解析中に入力ファイルが変更されました。結果は採用しません。")
    overall_rms = float(np.sqrt(sum_squares.sum()/(total_frames*channels)))
    overall_peak = float(peaks_global.max())
    warnings = [
        "入力は全ミックスです。ボーカルと伴奏を分離していません。",
        "低エネルギー率は全ミックスの20 ms窓が-50 dBFS未満の割合。無音・息継ぎ・無呼吸の判定ではありません。",
        "ピークはデコード後のサンプルピーク。true peak、LUFS、音圧(dB SPL)は未測定です。",
        "スペクトル解析は最大22,050 Hzに再標本化。11,025 Hzより高い帯域は評価できません。",
        "区間の端でFFT窓に収まらないサンプルはスペクトル集計の対象外。RMSとピークには含みます。",
        "波形図はmin/max包絡、スペクトログラム図は時間方向max-poolの要約図。原音の全サンプルではありません。",
        "SHA-256は元ファイルの同一性確認用。音楽識別用の音響フィンガープリントではありません。",
    ]
    if near_count.sum():
        warnings.append("絶対振幅0.999以上のサンプルを検出。閾値到達だけではクリッピングを確定できません。")
    evidence = {
        "schema_version": "1.0.0", "app_version": __version__,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": dict(info, sha256=file_hash),
        "selection": {"start_sec": start/sr, "end_sec": stop/sr,
                      "start_frame": start, "end_frame_exclusive": stop,
                      "duration_sec": (stop-start)/sr, "segment_sec": config.segment_sec},
        "method": {"level_reference": "amplitude 1.0 = 0 dBFS; zero amplitude -> null",
                   "channel_aggregation": "equal-channel mean power (not waveform downmix)",
                   "analysis_sample_rate_hz": analysis_sr, "window": "periodic Hann",
                   "fft_size": FFT_SIZE, "hop_samples": HOP, "fft_padding": False,
                   "centroid_weighting": "sqrt(mean channel power), averaged over segment frames",
                   "rolloff": "85% cumulative power", "quiet_threshold_dbfs": QUIET_DBFS,
                   "near_full_scale_threshold": NEAR_FS, "tempo_scope": "selected range only",
                   "waveform_display": "per-channel min/max bins", "spectrogram_display": "max-pooled mean-channel STFT power; dB relative to selected-range peak"},
        "runtime": {"python": platform.python_version(), "numpy": np.__version__,
                    "scipy": scipy.__version__, "soundfile": sf.__version__,
                    "libsndfile": sf.__libsndfile_version__, "platform": platform.system()},
        "summary": {"status": "measured", "rms_dbfs": dbfs(overall_rms),
                    "sample_peak_dbfs": dbfs(overall_peak),
                    "crest_factor_db": dbfs(overall_peak/overall_rms) if overall_rms else None,
                    "near_full_scale_sample_count": int(near_count.sum()),
                    "rms_per_channel_dbfs": [dbfs(float(v)) for v in np.sqrt(sum_squares/total_frames)],
                    "segment_count": len(rows)},
        "tempo": _tempo(np.array(energy_t), np.array(energy_r)),
        "segments": rows,
        "not_analyzed": ["breath_count", "vocal_phrase_duration", "syllable_density", "lyrics",
                         "vocal_pitch", "key", "instruments", "genre", "emotion", "speaker_identity",
                         "AI_generation_detection", "lufs", "true_peak"],
        "limitations": warnings,
        "privacy": {"network_requests": False, "original_audio_modified": False,
                    "original_audio_in_export": False, "absolute_source_path_in_export": False},
    }
    update(100, "解析完了。GPTへ渡すパックを保存できます。")
    freqs = np.fft.rfftfreq(FFT_SIZE, 1/analysis_sr)
    return Result(evidence, np.array(wt), np.array(wmin).T, np.array(wmax).T,
                  np.array(st), freqs, np.array(sp).T if sp else np.zeros((len(freqs), 0)))
