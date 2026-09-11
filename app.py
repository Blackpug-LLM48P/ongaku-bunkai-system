#!/usr/bin/env python3
"""Desktop entrypoint; optional CLI for headless verification."""

import argparse
import os
from pathlib import Path

# Conservative defaults for older MacBooks; respect deliberate user settings.
for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(name, "1")


def main():
    parser = argparse.ArgumentParser(description="音楽分解室 — local audio evidence for GPT")
    parser.add_argument("--analyze", type=Path, help="CLI: analyze a local audio file")
    parser.add_argument("--out", type=Path, default=Path.cwd(), help="Existing output directory")
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--end", type=float)
    parser.add_argument("--segment", type=float, default=5)
    parser.add_argument("--question", default="")
    args = parser.parse_args()
    if args.analyze:
        from ongaku.analysis import Config, analyze
        from ongaku.evidence import export_pack
        try:
            result = analyze(args.analyze, Config(args.start, args.end, args.segment))
            folder, archive = export_pack(result, args.out, args.question)
        except Exception as exc:
            parser.exit(1, f"解析に失敗しました: {exc}\n")
        print(f"Evidence folder: {folder}\nZIP: {archive}\nNo audio uploaded or modified.")
    else:
        from ongaku.ui import main as ui_main
        ui_main()


if __name__ == "__main__":
    main()
