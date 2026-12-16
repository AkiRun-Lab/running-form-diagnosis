# 仕様書 — ランニングフォーム診断

## システム概要

| 項目 | 内容 |
|------|------|
| アプリ名 | ランニングフォーム診断 |
| バージョン | 1.13.0 |
| フレームワーク | Streamlit |
| ホスティング | Streamlit Community Cloud |
| 本番URL | https://running-form-diagnosis.streamlit.app/ |
| AIバックエンド | Google Gemini API（google-genai SDK） |
| リポジトリ | https://github.com/AkiRun-Lab/running-form-diagnosis |

---

## アーキテクチャ

```
ユーザー（ブラウザ）
  ↓ 動画アップロード
Streamlit app.py（画面）→ src/job.py（バックグラウンドのスレッドで[0]〜[5]を実行。画面の再実行では中断・二重実行しない）
  ↓
[0] ローカル姿勢推定（測定層・src/measurement.py・MEASUREMENT_ENABLED時のみ）
    ・一時ファイル化した動画をMediaPipe PoseLandmarkerで解析（Gemini非依存・ローカル実行）
    ・ケイデンス・体幹前傾角・上下動比・オーバーストライド指標・接地時間比を計測
    ・失敗（側面撮影でない・検出不能等）時は例外を投げず ok=False を返し、以降は測定なしで続行
    ・側面のとき：手前側の膝・股関節・肘の角度とキーフレーム3場面を計算（src/pose_angles.py）し、一時ファイル削除前に骨格静止画を生成（src/overlay.py）。画像・角度はGeminiに送らない
  ↓
[1] Gemini Files API
    動画をアップロード → ACTIVE 状態になるまでポーリング
  ↓
[2] 動画長さチェック（Python側・Files APIメタデータ）
    ・video_metadata.video_duration で 5秒以上5分以下か確認
    → 範囲外の場合はファイルを削除してエラーを返す
  ↓
[3] gemini-3.5-flash-lite（スクリーニング）
    ・全身が映っているか
    ・ランナー（人物）が映っているか
    → {"ok": bool, "reason": str} を返す
  ↓ ok=True の場合のみ
[4] gemini-3.8-flash（フォーム診断）
    ・thinking_level=high で深層推論
    ・接地・骨盤・腕振り・上下動・疲労による代償動作を分析
    ・[0]の実測値が得られていればプロンプトに注入し、診断根拠として使用
    → マークダウン形式の診断レポートを返す
  ↓
[5] Gemini Files API からファイルを削除（cleanup）
  ↓
Streamlit 結果画面（スコア・計測カード（試験版）・フォームの骨格チェック（β）・動画で確かめる・本文3カード・CTA）+ Markdown ダウンロードボタン
```

---

## Gemini API パラメータ

### スクリーニング（gemini-3.5-flash-lite）

| パラメータ | 値 | 理由 |
|-----------|-----|------|
| max_output_tokens | 256 | JSON のみを返すため小さく設定 |

※ `temperature` / `top_p` / `top_k` は全 Gemini 3.x モデルで非推奨のため指定しない。

### 診断（gemini-3.8-flash）

| パラメータ | 値 | 理由 |
|-----------|-----|------|
| max_output_tokens | 24576 | 詳細な診断レポートに対応（thinkingトークンも消費するため、本文の必要量にthinking_level=highの余裕を上乗せ） |
| thinking_level | high | 接地・骨盤・腕振りの物理的因果関係の深い推論のために最大段階を指定 |
| seed | 42 | 診断再現性向上のための固定シード（ベストエフォート。詳細は`docs/reproducibility-phase0.md`） |

※ `temperature` / `top_p` / `top_k` は Gemini 3.8 Flash のデフォルト設定に最適化済みのため非推奨（指定しない）

---

## ファイル構成

```
running-form-diagnosis/
├── app.py                      # メインUIエントリポイント
├── requirements.txt            # 依存パッケージ
├── packages.txt                # Streamlit Cloud aptパッケージ（opencv-contrib実行時依存）
├── .gitignore
├── .streamlit/
│   ├── config.toml             # テーマ設定（ダークテーマ・シアン系）
│   ├── secrets.toml            # APIキー（gitignore済み・本番はStreamlit Secrets）
│   └── secrets.toml.example   # テンプレート
├── models/
│   └── pose_landmarker_lite.task  # MediaPipe Poseモデル（測定層・リポジトリ同梱）
├── src/
│   ├── job.py                  # 診断1回分の処理（バックグラウンド実行）
│   ├── result_view.py          # 診断結果の表示整形（純粋関数）
│   ├── config.py               # モデル名・APIパラメータ定数
│   ├── screener.py             # gemini-3.5-flash-lite によるスクリーニング
│   ├── analyzer.py             # アップロード・診断（gemini-3.8-flash）・クリーンアップ
│   ├── measurement.py          # MediaPipe姿勢推定による測定層（フェーズ2・Gemini非依存）
│   ├── pose_angles.py          # 関節角度・脚の左右補正・キーフレーム選定（純粋関数・v1.14.0）
│   ├── overlay.py              # キーフレームの骨格静止画生成（OpenCV・v1.14.0）
│   ├── prompts.py              # システムインストラクション・プロンプトテンプレート（実測値注入含む）
│   └── ui/
│       ├── components.py       # 結果画面の部品
│       ├── input_view.py       # ヘッダー・入力・診断中・フッターの部品
│       └── styles.css
├── tests/                      # pytest（API呼び出しなし。python -m pytest tests）
├── tools/
│   ├── reproducibility_test.py # 診断再現性測定CLI（--measureで測定層を統合検証可）
│   ├── measure_video.py        # 測定層単体の検証スクリプト（--save-overlayで静止画も保存）
│   └── preview_result.py       # Geminiを呼ばない結果画面プレビュー（開発用）
└── docs/
    ├── user-manual.md          # ユーザーマニュアル
    ├── specification.md        # 本ファイル
    ├── pose-metrics-design.md  # フェーズ2（測定層）設計文書
    └── reproducibility-phase0.md  # 診断再現性フェーズ0測定レポート
```

---

## 依存パッケージ

```
streamlit==1.68.*
google-genai==2.11.0
streamlit-cookies-controller==0.0.4
mediapipe==0.10.35
```

MediaPipeの依存でopencv-contrib-pythonが導入され、cv2はこれで提供される
（`opencv-python-headless` は二重インストール回避のため追加しない）。
Streamlit Cloud（Linux）ではopencv-contribの実行時依存として `packages.txt`
（`libgl1`・`libgles2`・`libegl1`・`libglib2.0-0t64`）が必要。

---

## システムインストラクション（診断用）

```
バイオメカニクスと運動生理学に精通した世界的レベルのランニングコーチ兼データアナリスト。
接地・骨盤・腕振り・上下動・疲労による代償動作を力学的に分析し、マージナル・ゲインを特定する。
精神論は排除し、物理法則に基づいた客観的フィードバックのみ提供。日本語で出力。
```

---

## 動画アップロード仕様

| 項目 | 仕様 |
|------|------|
| 対応形式 | MP4 / MOV / AVI / WEBM |
| 最大サイズ | 200MB |
| 推奨時間 | 20〜60秒 |
| 最短 / 最長 | 5秒 / 5分 |
| アップロード先 | Gemini Files API（診断後に自動削除） |
| ポーリング間隔 | 2秒 |
| タイムアウト | 120秒 |

---

## Streamlit Cloud へのデプロイ手順

1. [Streamlit Cloud](https://streamlit.io/cloud) にログイン
2. 「New app」→ リポジトリ `AkiRun-Lab/running-form-diagnosis` を選択
3. Main file: `app.py`
4. 「Advanced settings」→「Secrets」に以下を入力：
   ```toml
   GEMINI_API_KEY = "your-api-key"
   ```
5. 「Deploy」をクリック

---

## エラーハンドリング

| エラーコード | 原因 | ユーザーへの表示 |
|-------------|------|----------------|
| 404 NOT_FOUND | モデル名が無効 | エラーメッセージ（詳細） |
| 429 RATE_LIMITED | APIレート制限 | 「しばらく待ってから再試行してください」 |
| 503 SERVICE_UNAVAILABLE | APIサーバー障害 | 「APIが一時的に利用できません」 |
| FAILED（ファイル状態） | 動画処理エラー | 「別の動画ファイルをお試しください」 |
| タイムアウト（120秒超） | 動画が大きすぎる | 「短い動画か圧縮された動画をお試しください」 |
| スクリーニングNG | 全身が映っていない等 | スクリーニング結果の理由を表示 |

---

## テーマ設定

| 項目 | 値 |
|------|-----|
| ベーステーマ | dark |
| プライマリカラー | #22D3EE（シアン） |
| 背景色 | #0B0F17 |
| サブ背景色 | #131A24 |
| テキスト色 | #E8EDF3 |
