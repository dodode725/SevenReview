# SevenReview の構成

## 起動とテスト

`main.py` は `sevenreview.app.run()` を呼び出します。Windows の配布ランチャーもこのファイルを起動します。`smoke_test.py` はランチャーの `--self-test` と開発環境で共用する入口です。実際の GUI 試験は `scripts/smoke_test.py` にあります。

| 変更したい部分 | 主なファイル |
| --- | --- |
| 画面構成・イベント | `sevenreview/ui/layout.py`、`ui/window.py` |
| 動画の読込・フレーム移動 | `playback/session.py`、`playback/movie.py`、`playback/direct_review.py` |
| 録画設定・ショートカット・録画状態 | `ui/record_settings.py`、`ui/shortcuts.py`、`ui/record_manager.py` |
| 録画の開始と終了・共通時計 | `recording/recorder.py`、`core/clock.py` |
| 画面・カメラ・音声機器 | `recording/screen.py`、`recording/camera_feed.py`、`recording/audio_devices.py` |
| 圧縮・軽量録画・合成 | `recording/encoding.py`、`recording/playlow.py`、`recording/mixdown.py` |
| Raw Input・CSV | `input/rawinput.py`、`input/capture.py` |
| 階段の照合・時間差・映像推定 | `analysis/stairs.py`、`analysis/timing.py`、`analysis/lane_notes.py` |
| 解析の実行・タイムライン | `ui/timing_ui.py`、`ui/widgets.py` |
| JSON 保存・旧版と共有するファイル名 | `core/storage.py` |

表の各フォルダーは `sevenreview/` 配下です。`ui/window.py` の Main が Qt のウィンドウとリソースの寿命を管理します。画面操作は session、playback、annotations、sync の各モジュールに分かれ、同じウィンドウの状態を参照します。ウィジェットを追加する際は `layout.py` の生成順と、シグナルが参照する先を確認してください。

## 変更時に守ること

- 入力イベントは受信時に単調時計で記録します。CSV の経過時刻はナノ秒、レビュー中のイベントと動画の表示時刻はマイクロ秒、画面の時間差はミリ秒です。記録単位は機器の精度を保証しません。
- PlayLow の圧縮待ちは最新の画面1枚です。欠けた時刻は素材の PTS に残し、合成時に前の絵を保持します。録画待機に移るときはバックグラウンドのノーツ読取を中断します。
- 期待譜面は手入力・CSV を優先します。推定を明示的に消した状態と、未解析の状態を区別します。
- 録画素材と初回の合成動画は同じフォルダーと `review_id` で編集状態を共有します。通常動画はパス・ファイルサイズ・更新時刻を使います。保存形式を変える場合は `tests/test_sessions.py` を更新してください。
- カメラ映像、実プレイ動画、手元のモデル、ログ、設定、端末のパスをリポジトリに追加しないでください。デモとテストには合成データを使います。

## ローカルの検証

Windows 11 x64、Python 3.13、README の仮想環境を使用します。Ruff は開発用で配布アプリの実行には不要です。

```powershell
.\.venv\Scripts\python.exe -m pip install ruff==0.17.8
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -v
.\.venv\Scripts\python.exe -X utf8 smoke_test.py
```

GitHub Actions は Windows で同じ検査を実行します。GUI はオフスクリーンで検証します。実機のカメラ交渉、WASAPI 排他、ゲームにフォーカスがある状態の専コン入力とプレイ中の負荷は別途確認が必要です。
