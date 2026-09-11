"""Windows-inspired desktop chrome; portable Tk runtime, macOS first."""

from __future__ import annotations

import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

from . import __version__
from .analysis import Cancelled, Config, analyze, inspect_file, validate_config
from .evidence import draw_figures, export_pack, fmt, handoff, parse_request, summary
from .recipe import CARBONARA

BG = "#edf1f7"
FG = "#17243a"
BLUE = "#2563eb"


def parse_time(value: str, *, optional: bool = False) -> float | None:
    value = value.strip()
    if not value and optional:
        return None
    parts = value.split(":")
    if len(parts) not in (1, 2, 3) or any(not p.strip() for p in parts):
        raise ValueError("時刻は秒、分:秒、時:分:秒で指定してください。")
    nums = [float(p) for p in parts]
    if len(nums) > 1 and any(not 0 <= p < 60 for p in nums[1:]):
        raise ValueError("コロン後の分・秒は0以上60未満です。")
    result = 0.0
    for n in nums:
        result = result*60+n
    return result


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.path: Path | None = None
        self.info = None
        self.result = None
        self.canvas = None
        self.last_pack = None
        self.busy = False
        self.expected_hash = None
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.start = tk.StringVar(value="0:00")
        self.end = tk.StringVar(value="")
        self.segment = tk.StringVar(value="5")
        self.file_label = tk.StringVar(value="音声ファイルを選択してください")
        self.file_info = tk.StringVar(value="WAV · FLAC · MP3 · OGG · AIFF / 最大15分の区間を解析")
        self.status = tk.StringVar(value="準備完了 / 入力音源は変更しません")
        root.title(f"音楽分解室 — GPT Evidence Desk {__version__}")
        width = min(1180, root.winfo_screenwidth()-60)
        height = min(850, root.winfo_screenheight()-90)
        root.geometry(f"{max(960,width)}x{max(640,height)}")
        root.minsize(960, 640)
        root.configure(background=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=("Helvetica Neue" if sys.platform == "darwin" else "Segoe UI", 11))
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("TButton", padding=(12, 8), background="#ffffff", foreground=FG)
        style.map("TButton", background=[("active", "#dce8ff")], foreground=[("disabled", "#64748b")])
        style.configure("Primary.TButton", background=BLUE, foreground="white")
        style.map("Primary.TButton", background=[("active", "#1d4ed8"), ("disabled", "#cbd5e1")])
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(18, 10), background="#e1e7f0", foreground=FG)
        style.map("TNotebook.Tab", background=[("selected", "white")], foreground=[("selected", BLUE)])
        style.configure("Title.TLabel", font=("Helvetica Neue", 24, "bold"))
        style.configure("Muted.TLabel", foreground="#53657f")
        style.configure("Metric.TLabel", font=("Helvetica Neue", 14, "bold"))

        header = ttk.Frame(root, padding=(22, 14))
        header.pack(fill="x")
        ttk.Label(header, text="音楽分解室", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text="  GPT EVIDENCE DESK  /  LOCAL ONLY", style="Muted.TLabel").pack(side="left", padx=15)
        ttk.Label(header, text="macOS  ·  Windows-style UI", style="Muted.TLabel").pack(side="right")
        source = ttk.Frame(root, padding=(22, 0, 22, 12))
        source.pack(fill="x")
        self.choose_button = ttk.Button(source, text="音源を開く…", command=self.choose)
        self.choose_button.pack(side="left", padx=(0, 14))
        source_text = ttk.Frame(source)
        source_text.pack(side="left", fill="x", expand=True)
        ttk.Label(source_text, textvariable=self.file_label, font=("Helvetica Neue", 12, "bold"), wraplength=770).pack(anchor="w")
        ttk.Label(source_text, textvariable=self.file_info, style="Muted.TLabel").pack(anchor="w", pady=(3, 0))

        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True, padx=22)
        analysis_tab = ttk.Frame(self.tabs, padding=14)
        export_tab = ttk.Frame(self.tabs, padding=18)
        limits_tab = ttk.Frame(self.tabs, padding=18)
        recipe_tab = ttk.Frame(self.tabs, padding=18)
        for tab, name in ((analysis_tab,"01 解析"),(export_tab,"02 GPTへ渡す"),(limits_tab,"仕様と限界"),(recipe_tab,"カルボナーラ")):
            self.tabs.add(tab, text=name)
        self.analysis_tab, self.export_tab = analysis_tab, export_tab

        options = ttk.Frame(analysis_tab)
        options.pack(side="left", fill="y", padx=(0, 18))
        ttk.Label(options, text="解析範囲", font=("Helvetica Neue", 13, "bold")).pack(anchor="w", pady=(0, 10))
        self.entries = []
        for label, var in (("開始（秒 / 分:秒）", self.start), ("終了（空欄 = 曲末）", self.end), ("集計幅（0.5～30秒）", self.segment)):
            ttk.Label(options, text=label).pack(anchor="w", pady=(5, 3))
            entry = ttk.Entry(options, textvariable=var, width=23)
            entry.pack(fill="x", pady=(0, 7))
            self.entries.append(entry)
        self.analyze_button = ttk.Button(options, text="解析する", style="Primary.TButton", command=self.run, state="disabled")
        self.analyze_button.pack(fill="x", pady=(10, 6))
        self.cancel_button = ttk.Button(options, text="キャンセル", command=self.cancel.set, state="disabled")
        self.cancel_button.pack(fill="x")
        ttk.Separator(options).pack(fill="x", pady=14)
        self.metrics = ttk.Label(options, text="測定値はここに表示", justify="left", wraplength=210, style="Metric.TLabel")
        self.metrics.pack(anchor="w")
        ttk.Label(options, text="加工・録音・自動送信なし\n原音はこの端末に残ります。\n\n歌詞・息継ぎ・感情は未解析。\n低エネルギー ≠ 無呼吸", justify="left", style="Muted.TLabel").pack(anchor="w", pady=18)
        self.plot_area = ttk.Frame(analysis_tab)
        self.plot_area.pack(side="left", fill="both", expand=True)
        self.placeholder = ttk.Label(self.plot_area, text="音源を開き、解析する区間を選んでください。\n\n波形とスペクトログラムはここに表示されます。\n結果の解釈は、証拠パックを受け取ったGPTへ。", justify="center", anchor="center", style="Muted.TLabel")
        self.placeholder.pack(fill="both", expand=True)

        ttk.Label(export_tab, text="測定結果を、次のGPTとの会話へ。", font=("Helvetica Neue", 16, "bold")).pack(anchor="w")
        ttk.Label(export_tab, text="① パックを保存  →  ② 引き継ぎ文をコピー  →  ③ GPTに解析ファイルを添付", style="Muted.TLabel").pack(anchor="w", pady=7)
        ttk.Label(export_tab, text="GPTに聞きたいこと（任意・2,000文字まで）").pack(anchor="w", pady=(10, 4))
        self.question = ScrolledText(export_tab, height=3, wrap="word", font=("Helvetica Neue", 12), relief="solid", borderwidth=1)
        self.question.pack(fill="x")
        actions = ttk.Frame(export_tab)
        actions.pack(fill="x", pady=12)
        self.save_button = ttk.Button(actions, text="解析パックを保存…", style="Primary.TButton", command=self.save, state="disabled")
        self.copy_button = ttk.Button(actions, text="GPT引き継ぎ文をコピー", command=self.copy, state="disabled")
        self.gpt_button = ttk.Button(actions, text="ChatGPTを開く ↗", command=self.open_gpt)
        for button in (self.save_button, self.copy_button, self.gpt_button):
            button.pack(side="left", padx=(0, 8))
        request_bar = ttk.Frame(export_tab)
        request_bar.pack(fill="x", pady=(0, 10))
        self.request_button = ttk.Button(request_bar, text="GPTの再解析要求JSONを読み込む…", command=self.load_request, state="disabled")
        self.request_button.pack(side="left")
        self.folder_button = ttk.Button(request_bar, text="保存フォルダーを開く", command=self.open_folder, state="disabled")
        self.folder_button.pack(side="left", padx=8)
        ttk.Label(export_tab, text="GPTへのファイル添付は手動です。このアプリは送信もモデル選択も行いません。", style="Muted.TLabel").pack(anchor="w", pady=(0, 8))
        self.preview = self.text_area(export_tab, "解析後、ここに根拠と限界を表示します。")
        limits = """仕様と限界

実行先はMacBook。Windows風なのは画面内のUIです。
音源は読み取り専用。ローカルの音響計算にLLM・API・GPUは使いません。
外部接続は「ChatGPTを開く」を押したときのブラウザーだけです。

測定：RMS、サンプルピーク、クレストファクター、左右別レベル、
低エネルギー率、ゼロ交差率、スペクトル重心、85%ロールオフ、帯域パワー。
推定：選択区間の振幅周期に基づくBPM候補（拍の正解ではありません）。
未解析：歌詞、声の音程、息継ぎ、音節数、キー、感情、楽器、AI生成判定。

スペクトルは最大22,050 Hzに再標本化した内部コピーで計算します。
元音源の書き換えはしません。11,025 Hz以上の高域評価には使えません。
レベルは元のサンプルレートで計算。LUFS・true peakではありません。

1回の解析区間：50 ms～15分 / 集計幅：0.5～30秒
1～2チャンネル、8～192 kHz、最大2 GiB。
WAV / FLAC / MP3 / OGG / AIFF対応。M4Aと動画は初版では未対応です。
処理は区間ごとに実行し、元音源全体をメモリーに展開しません。
キャンセルは処理区間の境界等で反映されます。

原音、絶対パス、カルボナーラは解析パックに含みません。
ただし元ファイル名、音源ハッシュ、特徴量は含みます。共有前に確認してください。
元ファイルのSHA-256と出力ファイルのハッシュを残します。

測定 → GPTへの引き継ぎ → GPTの再解析要求JSON → 範囲を確認 → 再解析。
要求JSONには音源IDと時刻だけを受け入れ、コマンドやファイルパスは受け入れません。
JSONを読み込んだだけでは解析は始まりません。
"""
        self.text_area(limits_tab, limits)
        self.text_area(recipe_tab, CARBONARA)
        footer = ttk.Frame(root, padding=(22, 10))
        footer.pack(fill="x")
        self.progress = ttk.Progressbar(footer, mode="determinate", maximum=100, length=220)
        self.progress.pack(side="right")
        ttk.Label(footer, textvariable=self.status, style="Muted.TLabel").pack(side="left")
        root.bind("<Control-o>", lambda event: self.choose())
        if sys.platform == "darwin":
            root.bind("<Command-o>", lambda event: self.choose())
        root.after(80, self.poll)

    @staticmethod
    def text_area(parent, text):
        widget = ScrolledText(parent, wrap="word", font=("Helvetica Neue", 12), relief="flat", background="#ffffff", foreground=FG, padx=16, pady=12)
        widget.insert("1.0", text)
        widget.configure(state="disabled")
        widget.pack(fill="both", expand=True)
        return widget

    def choose(self):
        if self.busy:
            return
        chosen = filedialog.askopenfilename(title="解析する音声を選択", filetypes=[("音声", "*.wav *.wave *.flac *.mp3 *.ogg *.aif *.aiff"), ("すべて", "*")])
        if not chosen:
            return
        try:
            info = inspect_file(chosen)
        except Exception as exc:
            messagebox.showerror("音源を開けません", str(exc))
            return
        self.path, self.info, self.result = Path(chosen), info, None
        self.expected_hash = None
        self.start.set("0:00")
        self.end.set("")
        self.file_label.set(info["name"])
        self.file_info.set(f"{info['duration_sec']:.2f} 秒  ·  {info['sample_rate_hz']:,} Hz  ·  {info['channels']} ch  ·  {info['format']} / {info['subtype']}")
        self.metrics.configure(text="未解析")
        self.progress["value"] = 0
        self.set_busy(False)
        if self.canvas:
            self.canvas.get_tk_widget().destroy()
            self.canvas.figure.clear()
            self.canvas = None
        self.placeholder.pack(fill="both", expand=True)
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", "この音源はまだ解析していません。")
        self.preview.configure(state="disabled")
        self.status.set("音源を読み取りました。区間を確認して解析してください。")

    def config(self):
        return Config(parse_time(self.start.get()), parse_time(self.end.get(), optional=True), float(self.segment.get()))

    def set_busy(self, busy):
        self.busy = busy
        self.choose_button.configure(state="disabled" if busy else "normal")
        self.analyze_button.configure(state="normal" if self.path and not busy else "disabled")
        self.cancel_button.configure(state="normal" if busy else "disabled")
        for entry in self.entries:
            entry.configure(state="disabled" if busy else "normal")
        for button in (self.save_button, self.copy_button, self.request_button):
            button.configure(state="normal" if self.result and not busy else "disabled")

    def run(self):
        if self.busy or not self.path:
            return
        try:
            config = self.config()
            validate_config(config, self.info)
        except Exception as exc:
            messagebox.showerror("解析範囲を確認してください", str(exc))
            return
        self.cancel.clear()
        self.result = None
        if self.canvas:
            self.canvas.get_tk_widget().destroy()
            self.canvas.figure.clear()
            self.canvas = None
        self.placeholder.configure(text="解析しています。キャンセル可能です。")
        self.placeholder.pack(fill="both", expand=True)
        self.metrics.configure(text="解析中")
        self.set_busy(True)
        self.progress["value"] = 0
        source, expected = self.path, self.expected_hash

        def worker():
            try:
                result = analyze(source, config, cancel=self.cancel,
                                 progress=lambda p, m: self.events.put(("progress", (p, m))))
                if expected and result.evidence["source"]["sha256"] != expected:
                    raise ValueError("音源が変更されており、GPTの再解析要求と一致しません。音源を開き直してください。")
                self.events.put(("done", result))
            except Cancelled as exc:
                self.events.put(("cancelled", str(exc)))
            except Exception as exc:
                self.events.put(("error", str(exc)))
        threading.Thread(target=worker, name="local-audio-analysis", daemon=True).start()

    def poll(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "progress":
                    self.progress["value"], message = data
                    self.status.set(message)
                elif kind == "done":
                    self.result = data
                    self.set_busy(False)
                    self.render()
                else:
                    self.set_busy(False)
                    self.placeholder.configure(text="測定結果はありません。条件を確認して再度解析してください。")
                    self.metrics.configure(text="未解析")
                    self.status.set(data)
                    if kind == "error":
                        messagebox.showerror("解析できませんでした", data)
        except queue.Empty:
            pass
        self.root.after(80, self.poll)

    def render(self):
        if self.canvas:
            self.canvas.get_tk_widget().destroy()
            self.canvas.figure.clear()
        self.placeholder.pack_forget()
        self.canvas = FigureCanvasTkAgg(draw_figures(self.result, combined=True)[0], master=self.plot_area)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.canvas.draw()
        e = self.result.evidence
        self.metrics.configure(text=f"RMS {fmt(e['summary']['rms_dbfs'])} dBFS\n\nPeak {fmt(e['summary']['sample_peak_dbfs'])} dBFS\n\nBPM候補 {fmt(e['tempo']['bpm'])}\n\n{len(e['segments'])} 区間を測定")
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", summary(e))
        self.preview.configure(state="disabled")
        self.status.set("解析完了。『02 GPTへ渡す』から保存できます。")

    def ensure_current(self):
        if not self.result or self.busy:
            raise ValueError("先に音源を解析してください。")
        start, stop = validate_config(self.config(), self.result.evidence["source"])
        sel = self.result.evidence["selection"]
        if (start, stop, self.config().segment_sec) != (sel["start_frame"], sel["end_frame_exclusive"], sel["segment_sec"]):
            raise ValueError("解析条件が変更されています。もう一度『解析する』を押してください。")
        question = self.question.get("1.0", "end").strip()
        if len(question) > 2000:
            raise ValueError("GPTへの質問は2,000文字以内にしてください。")
        return question

    def save(self):
        try:
            question = self.ensure_current()
            output = filedialog.askdirectory(title="解析パックの保存先を選択")
            if not output:
                return
            self.status.set("解析パックを書き出しています…")
            self.root.update_idletasks()
            self.last_pack, archive = export_pack(self.result, output, question)
            self.folder_button.configure(state="normal")
            self.status.set(f"保存完了：{archive.name} / GPTへの添付は手動です")
            messagebox.showinfo("保存しました", f"{archive}\n\nGPT_HANDOFF.mdの文章とanalysis.jsonをGPTへ渡してください。\n元音源は含まれていません。")
        except Exception as exc:
            self.status.set("保存未完了。保存先・条件を確認してください。")
            messagebox.showerror("保存できませんでした", str(exc))

    def copy(self):
        try:
            question = self.ensure_current()
            text = handoff(self.result.evidence, question)
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.status.set("引き継ぎ文をコピーしました。analysis.jsonも忘れずに添付してください。")
        except Exception as exc:
            messagebox.showerror("コピーできませんでした", str(exc))

    def load_request(self):
        if self.busy or not self.result:
            return
        chosen = filedialog.askopenfilename(title="GPTの再解析要求JSONを選択", filetypes=[("JSON", "*.json")])
        if not chosen:
            return
        try:
            if Path(chosen).stat().st_size > 8192:
                raise ValueError("再解析要求は8 KiB以下にしてください。")
            config, question = parse_request(Path(chosen).read_text(encoding="utf-8-sig"), self.result.evidence)
            self.expected_hash = self.result.evidence["source"]["sha256"]
            self.start.set(f"{config.start_sec:.6f}")
            self.end.set(f"{config.end_sec:.6f}")
            self.segment.set(str(config.segment_sec))
            self.question.delete("1.0", "end")
            self.question.insert("1.0", question)
            self.tabs.select(self.analysis_tab)
            self.status.set("再解析範囲をセットしました。内容を確認して『解析する』を押してください。")
        except Exception as exc:
            messagebox.showerror("再解析要求を読み込めません", str(exc))

    def open_gpt(self):
        webbrowser.open("https://chatgpt.com/")
        self.status.set("ブラウザーにChatGPTを開くよう依頼しました。データは送信していません。")

    def open_folder(self):
        if self.last_pack:
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(self.last_pack)])
            elif sys.platform == "win32":
                import os
                os.startfile(self.last_pack)
            else:
                subprocess.Popen(["xdg-open", str(self.last_pack)])

    def close(self):
        self.cancel.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()
