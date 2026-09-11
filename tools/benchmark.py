"""Reproducible synthetic end-to-end check. Never touches real user audio."""

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import soundfile as sf

from ongaku.analysis import Config, analyze
from ongaku.evidence import export_pack


def main():
    with tempfile.TemporaryDirectory(prefix="ongaku-benchmark-") as temp:
        root = Path(temp)
        source = root / "synthetic-stereo-3min.wav"
        sr = 48000
        timebase = np.arange(sr) / sr
        with sf.SoundFile(source, "w", samplerate=sr, channels=2, subtype="PCM_16") as f:
            for second in range(180):
                freq = 220 if second < 60 else 440 if second < 120 else 880
                amplitude = .2 if second < 60 else .45 if second < 120 else .1
                left = amplitude*np.sin(2*np.pi*freq*timebase)
                right = -left if second % 2 else left
                f.write(np.column_stack((left, right)))
        start = time.perf_counter()
        result = analyze(source, Config(segment_sec=5))
        analysis_seconds = time.perf_counter()-start
        export_start = time.perf_counter()
        folder, archive = export_pack(result, root, "60秒と120秒付近で何が変化したかを説明してください。")
        export_seconds = time.perf_counter()-export_start
        rows = result.evidence["segments"]
        assert len(rows) == 36
        assert rows[0]["spectral_centroid_hz"] < rows[12]["spectral_centroid_hz"] < rows[24]["spectral_centroid_hz"]
        assert rows[12]["rms_dbfs"] > rows[0]["rms_dbfs"] > rows[24]["rms_dbfs"]
        assert archive.is_file() and (folder / "analysis.json").is_file()
        print(json.dumps({"fixture": "synthetic 180 s, 48 kHz stereo PCM16",
                          "source_bytes": source.stat().st_size,
                          "analysis_seconds": round(analysis_seconds, 3),
                          "export_seconds": round(export_seconds, 3),
                          "zip_bytes": archive.stat().st_size,
                          "segments": len(rows), "ordered_frequency_and_level_changes": "pass"}, indent=2))


if __name__ == "__main__":
    main()
