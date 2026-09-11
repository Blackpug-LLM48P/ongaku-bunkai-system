# 音楽分解室 — GPT Evidence Desk

MacBookで音源を読み取り、GPTが根拠を参照できる解析パックに変換するローカルアプリ。
**Windows風のUI / 実行先はmacOS / 音源加工なし / API呼び出しなし。**

音楽を理解したふりをする自動解説器ではありません。測定と解釈を分け、
「音源 → ローカル測定 → GPTの解釈 → 必要な区間の再解析 → GPT」につなぎます。
カルボナーラの作り方もあります。別タブです。

## MacBookで起動

初版はPythonソース配布です。署名・公証済みの `.app` ではありません。
macOSのIntel / Apple Siliconで動作する構成ですが、古いmacOSでは依存ライブラリの
対応状況が異なります。Python 3.11～3.13とTkが必要です。初回ダウンロード後の解析はオフラインです。

1. [Python公式](https://www.python.org/downloads/macos/)のmacOS用Python 3.12を用意します。
2. このリポジトリをダウンロードして展開します（または `git clone`）。
3. ターミナルで展開先へ移動して `bash Launch.command` を実行します。
4. 初回だけ確認に `y` と答えると、プロジェクト内の `.venv` に依存関係を導入します。
5. 音源を選択し、「解析する」を押します。

実行権限のある `Launch.command` はFinderからも起動できます。macOSがブロックした場合、
セキュリティ機能を無効化せず、コードを確認して上のターミナル手順を使ってください。
パスに空白・日本語があっても引用符で囲んで実行できます。

手動セットアップ：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

`tkinter` のimportで失敗する場合は、Tkを同梱するPython公式macOSインストーラーを利用してください。
Homebrewなど別配布のPythonではTkの導入方法が異なります。このアプリはOS設定を変更しません。

## GPTへ戻す

1. 「02 GPTへ渡す」で、GPTに聞きたいことを入力します。
2. 「解析パックを保存」でフォルダーとZIPを書き出します。
3. 「GPT引き継ぎ文をコピー」し、この会話などのGPTへ貼り付けます。
4. **`analysis.json` と `waveform.png`、`spectrogram.png` を添付します。**
   ZIPを読める環境ならZIPでも可。引き継ぎ文のコピーだけでは解析データは渡りません。
5. GPTが追加で見たい区間を示したら、再解析要求JSONを保存してアプリに読み込みます。
6. 範囲を確認して「解析する」。新しいパックをGPTへ渡します。

「ChatGPTを開く」はブラウザーを開くだけです。ファイル・質問を自動送信せず、
モデルも自動選択しません。このアプリとChatGPTの契約・API料金は連動しません。

### 解析パック

| ファイル | 役割 |
|---|---|
| `analysis.json` | 全区間の測定・推定、時刻、単位を持つ項目名、解析条件、制約、実行バージョン |
| `summary.md` | 人間向け測定結果（最大先頭120区間。全区間はJSON） |
| `waveform.png` | チャンネル別min/max包絡図 |
| `spectrogram.png` | 全ミックスの時間周波数図 |
| `GPT_HANDOFF.md` | 根拠と不確実性を引き継ぐプロンプト |
| `reanalyze_request.example.json` | 安全な範囲再解析の入力例 |
| `manifest.json` | パック内ファイルのSHA-256とサイズ |
| `READ_ME_FIRST.txt` | 添付の手順 |

元の音源・絶対パス・カルボナーラは含みません。**元ファイル名、ハッシュ、特徴量は含む**ので、
共有前に内容を確認してください。特徴量が匿名データであるとは保証しません。
同じ保存先で再度実行しても、既存パックは上書きしません。

### GPTからの再解析要求

```json
{
  "source_sha256": "解析パックに記録されたSHA-256",
  "start_sec": 161.2,
  "end_sec": 169.85,
  "segment_sec": 0.5,
  "question": "この区間の音量とスペクトルの変化を説明してください。"
}
```

同一音源のハッシュ、有限の時刻、範囲内であることを検証します。
JSONの読み込みは入力欄を埋めるだけです。解析開始はユーザー操作が必要です。
任意コード、コマンド、URL、音源ファイルパスは受け入れません。

## 初版で測るもの / 測らないもの

| 区分 | 内容 |
|---|---|
| 測定 | 全区間と集計窓ごとのRMS・サンプルピーク・クレストファクター、左右別RMS、絶対振幅0.999以上のサンプル数 |
| 測定 | 20ms窓の低エネルギー率、ゼロ交差率、スペクトル重心、85%ロールオフ、帯域パワー比 |
| 推定 | 選択区間の振幅周期に基づくBPM候補。周期性スコアは確率ではない |
| 未解析 | 息継ぎ、音節密度、歌詞、声の音程、キー、楽器同定、感情、個人識別、AI生成判定、LUFS、true peak |

「低エネルギーを検出しなかった」ことから、歌手が息継ぎしなかったとは言えません。
伴奏で声が隠れることもあります。息継ぎや歌唱については追加の音源確認が必要です。
このアプリのBPM候補は本格的なビートトラッカーの代わりではありません。

### 計算条件

- 1～2ch、8～192 kHz、1ファイル最大2 GiB。1回の選択区間は50ms～15分。
- WAV / FLAC / MP3 / OGG / AIFF。M4A・MP4など動画は初版では非対応。
- 集計幅0.5～30秒。ストリーミング読み込みで、全曲のPCMを常駐させません。
- レベルは元サンプルで計算。振幅1.0を0 dBFSとし、RMSはチャンネル均等の平均パワー。
- スペクトルは各チャンネルを最大22,050 Hzに内部再標本化し、STFTパワーを平均。
  左右の逆相によるダウンミックス消失を避けます。元音源は変更しません。
- FFT 2048 / hop 256 / periodic Hann / 境界パディングなし。窓より短い区間のスペクトルは未測定。
- 図は要約表示。波形はmin/max包絡、スペクトログラムは時間方向max-pool。
  色のdBは**選択区間内の最大パワーを基準とする相対値**で、音圧や絶対dBFSではありません。
- ゼロ振幅のdB値はJSON `null`。スペクトルの`null`は`status`と併読。
- 再現性のため、出力にソースハッシュ、設定、Python・依存関係の実行バージョンを記録。

## CLI / テスト

```bash
python app.py --analyze /path/to/song.mp3 --out /path/to/output-folder --start 120 --end 140 --segment 1
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

テストは合成信号のみ使用します。実際のユーザー音源をリポジトリに入れません。
無音、440Hz正弦波、逆相ステレオ、120BPMパルス、時間境界、入力保持、
NaN拒否、無効な再解析要求、パックのハッシュ整合性、macOS上の4タブ起動を検証します。
画面がないLinux環境ではGUIテストは明示的にskipします。

初版の検証範囲と簡易ベンチマークは [VALIDATION.md](VALIDATION.md) を参照してください。
Intel・Apple SiliconのmacOS 15でGUIを含むテストを実行済みです。

## 使用した部品と参照先

NumPy・SciPy・Matplotlib・SoundFileを組み合わせた実装です。

- [SoundFile公式ドキュメント](https://python-soundfile.readthedocs.io/en/latest/) — 音源の読み取りとブロック処理
- [SciPy STFT](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.stft.html) — 窓と時刻・周波数の定義
- [Python Tkinter](https://docs.python.org/3/library/tkinter.html) — デスクトップUI

依存ライブラリのライセンスは各配布物のライセンスに従います。
本リポジトリ独自コードのライセンスは所有者による指定待ちです。
