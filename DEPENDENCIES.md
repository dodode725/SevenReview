# 依存関係と配布時の確認事項

このソース候補には外部ライブラリのバイナリ、学習済みモデル、実プレイ素材を含めていません。基本環境は `requirements.txt` で固定しています。

| 機能 | 利用するパッケージ | 確認箇所 |
| --- | --- | --- |
| ウィンドウ・描画 | PySide6_Essentials、shiboken6 | [Qt のライセンス案内](https://www.qt.io/development/open-source-lgpl-obligations) と選んだモジュール |
| 動画読書き、圧縮、カメラ | av、FFmpeg | [FFmpeg Legal](https://ffmpeg.org/legal.html)、実際のビルド設定と同梱コーデック |
| 画像処理 | numpy、opencv-contrib-python | wheel 内の第三者ライセンス、同梱 FFmpeg |
| 画面・機器・音声 | dxcam、comtypes、cv2_enumerate_cameras、PyAudioWPatch | wheel 内のライセンス、PortAudio 等の同梱物 |
| 任意の指先追跡 | mediapipe、Hand Landmarker | [モデルの配布元](https://ai.google.dev/edge/mediapipe/solutions/vision/hand_landmarker) と各ファイルの利用条件 |

実行ファイル化した場合は配布物を再度棚卸しし、該当する告知、ライセンス本文、対応するソースの提供方法、ライブラリの差し替え条件を確認してください。パッケージ名だけから一括で判断できません。この文書は第三者ライセンス本文の代用にはなりません。

本体には [MIT ライセンス](LICENSE) を適用しています。本体の複製や主要部分の配布時には著作権表示と許諾文を含めてください。外部のライブラリやモデルのライセンスは別途適用されます。
