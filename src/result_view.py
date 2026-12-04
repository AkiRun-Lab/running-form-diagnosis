"""
診断結果の表示整形（純粋関数）

AIの診断本文・スコア・計測値を、画面とダウンロード用Markdownに使うデータへ変換する。
診断の中身は変えない。見出しが想定と違う本文は分割せず、呼び出し側が全文を表示する。
"""
import re

from .config import GEMINI_FALLBACK_LABEL, SCORE_ITEMS

SECTION_TITLES = {1: "全体評価（良い点）", 2: "改善すべき点", 3: "具体的なトレーニング提案"}
# 「動画で確かめる」のボタン名（トレーニング提案の時刻は場面を指さないため対象外）
_SCENE_LABELS = {1: "良い点", 2: "改善点"}
MAX_SCENES = 8

_HEADING_RE = re.compile(r"^##[ \t]+([1-3])[.．][ \t]*.*$", re.MULTILINE)
# [0:03] [0:03-0:05] [0:03、0:15] のような角括弧。ペース（3:30/km）は角括弧で囲まれないため拾わない
_TIME_BRACKET_RE = re.compile(r"\[((?:\d{1,2}:[0-5]\d)(?:\s*[-–〜~、,，]\s*\d{1,2}:[0-5]\d)*)\](?!\()")
_TIME_RE = re.compile(r"(\d{1,2}):([0-5]\d)")

# metrics辞書のキー → (表示ラベル, 値のフォーマット関数, 単位)。順序は表示順
_MEASUREMENT_DISPLAY = [
    ("cadence", "ケイデンス（ピッチ）", lambda v: f"{v:.0f}", "歩/分"),
    ("trunk_lean", "体幹前傾角", lambda v: f"{v:.1f}", "°"),
    ("vertical_osc_ratio", "上下動比（対身長）", lambda v: f"{v:.1f}", "%"),
    ("overstride", "オーバーストライド指標（対身長）", lambda v: f"{v:.1f}", "%"),
    ("duty_factor", "接地時間比", lambda v: f"{v:.0f}", "%"),
]
_VIEW_LABELS = {"side_left": "側面", "side_right": "側面", "front_or_back": "前後方向"}


def split_sections(text):
    """本文を {1: 本文, 2: 本文, 3: 本文} に分ける。1〜3が順に1回ずつ揃わなければ None。

    最初の見出しより前に文章がある場合も、表示から落とさないよう None を返す。
    """
    heads = list(_HEADING_RE.finditer(text))
    if [int(h.group(1)) for h in heads] != [1, 2, 3] or text[:heads[0].start()].strip(" \n\t-"):
        return None
    ends = [h.start() for h in heads[1:]] + [len(text)]
    sections = {int(h.group(1)): re.sub(r"(?:^|\n)-{3,}\s*$", "", text[h.end():e].strip()).strip() for h, e in zip(heads, ends)}
    return sections if all(sections.values()) else None


def mark_times(text):
    """本文中の [0:03] を、時刻チップとして表示するためインラインコードにする"""
    return _TIME_BRACKET_RE.sub(r"`\1`", text)


def find_scenes(sections):
    """[(秒, "0:03 良い点"), ...] を時刻順に返す（同じ時刻・同じ種類は1つにまとめる）"""
    scenes = set()
    for number, label in _SCENE_LABELS.items():
        for bracket in _TIME_BRACKET_RE.finditer((sections or {}).get(number, "")):
            # 範囲は先頭の時刻だけ、列挙は全部
            for part in re.split(r"[、,，]", bracket.group(1)):
                m, s = map(int, _TIME_RE.search(part).groups())
                scenes.add((m * 60 + s, f"{m}:{s:02d} {label}"))
    return sorted(scenes)[:MAX_SCENES]


def overall_score(scores):
    return sum(scores.values()) / len(scores)


def lowest_items(scores):
    """最も低い項目のラベル。全項目が同点なら空（強調しない）"""
    low = min(scores.values())
    if low == max(scores.values()):
        return []
    return [label for key, label in SCORE_ITEMS.items() if scores[key] == low]


def measurement_display(measurements):
    """信頼できる計測値が1つ以上あるときだけ表示用データを返す（なければ None）

    Returns: {"rows": [(label, 値, 単位), ...], "window": "1.2〜8.4秒", "view_label": str}
    """
    if not measurements or not measurements.get("ok"):
        return None
    metrics = measurements.get("metrics") or {}
    rows = []
    for key, label, fmt, unit in _MEASUREMENT_DISPLAY:
        m = metrics.get(key)
        if m and m.get("reliable") and m.get("value") is not None:
            rows.append((label, fmt(m["value"]), unit))
    if not rows:
        return None
    start, end = measurements.get("window_start_sec") or 0.0, measurements.get("window_end_sec") or 0.0
    return {"rows": rows, "window": f"{start:.1f}〜{end:.1f}秒",
            "view_label": _VIEW_LABELS.get(measurements.get("view"), "不明")}


def fallback_note():
    return f"※ APIの混雑のため、代替モデル（{GEMINI_FALLBACK_LABEL}）で診断しました。"


def build_markdown(today, text, scores=None, measurements=None, context="", used_fallback=False):
    """ダウンロード用のMarkdown"""
    note = f"\n> {fallback_note()}\n" if used_fallback else ""
    ctx = f"\n> コンテキスト：{context}\n" if context else ""
    parts = [f"# ランニングフォーム診断レポート\n\n診断日：{today}{note}{ctx}\n\n---\n"]
    if scores:
        rows = "\n".join(f"| {label} | {scores[key]} |" for key, label in SCORE_ITEMS.items())
        parts.append(f"## 診断スコア\n\n| 項目 | スコア |\n|---|---|\n{rows}\n| **総合スコア** | **{overall_score(scores):.1f}** |\n\n---\n")
    display = measurement_display(measurements)
    if display:
        rows = "\n".join(f"| {label} | {value}{unit} |" for label, value, unit in display["rows"])
        parts.append(f"## フォーム計測結果（試験版）\n\n| 指標 | 値 |\n|---|---|\n{rows}\n\n"
                     f"解析区間：{display['window']}　撮影方向：{display['view_label']}\n\n---\n")
    return "\n".join(parts + [text])
