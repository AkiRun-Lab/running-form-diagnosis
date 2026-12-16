import cv2
import numpy as np

from src import overlay

LM = {
    "nose": [150, 40], "ear": [140, 38], "shoulder": [140, 80], "elbow": [150, 120], "wrist": [170, 140],
    "hip": [135, 150], "knee": [150, 190], "ankle": [140, 225], "heel": [135, 230],
    "foot_index": [165, 232],
}


def test_draw_skeleton_does_not_mutate_and_draws():
    frame = np.full((240, 320, 3), 128, np.uint8)
    orig = frame.copy()
    out = overlay.draw_skeleton(frame, LM)
    assert out.shape == frame.shape
    assert np.array_equal(frame, orig)
    assert (out != orig).any()
    assert tuple(out[190, 150]) == overlay._ACCENT_BGR or (out[185:195, 145:155] != 128).any()


def _make_video(path, n=30, w=320, h=240):
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 30, (w, h))
    assert vw.isOpened()
    for i in range(n):
        vw.write(np.full((h, w, 3), (i * 8) % 256, np.uint8))
    vw.release()


def _pose(size=(320, 240)):
    small = {k: [v[0] * 0.6 + 60, v[1] * 0.6 + 30] for k, v in LM.items()}  # 余白が収まる大きさ
    kf = lambda i: {"orig_idx": i, "sec": i / 30, "landmarks": small}
    return {"frame_size": list(size),
            "key_frames": {"contact": kf(5), "toe_off_ext": kf(12), "swing": None}}


def test_render_keyframes(tmp_path):
    p = tmp_path / "v.avi"
    _make_video(p)
    imgs = overlay.render_keyframes(str(p), _pose())
    assert set(imgs) == {"contact", "toe_off_ext"}
    for b in imgs.values():
        img = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
        assert img is not None
        h, w = img.shape[:2]
        assert h <= 640
        assert h <= 240            # 元より拡大しない
        assert abs(w / h - 0.75) < 0.02


def test_render_keyframes_size_mismatch_skipped(tmp_path):
    p = tmp_path / "v.avi"
    _make_video(p)
    assert overlay.render_keyframes(str(p), _pose(size=(640, 480))) == {}


def test_render_keyframes_skips_over_limit(tmp_path, monkeypatch):
    p = tmp_path / "v.avi"
    _make_video(p)
    monkeypatch.setattr(overlay, "_MAX_REREAD_FRAMES", 10)
    assert set(overlay.render_keyframes(str(p), _pose())) == {"contact"}


def test_compute_crop_aspect_and_bounds():
    x0, y0, x1, y1 = overlay.compute_crop(
        {k: tuple(v) for k, v in LM.items()}, 1920, 1080)
    assert abs((x1 - x0) / (y1 - y0) - 0.75) < 0.01
    assert 0 <= x0 < x1 <= 1920 and 0 <= y0 < y1 <= 1080


def test_compute_crop_clips_at_edges():
    lm = {"nose": (5, 5), "shoulder": (8, 20), "elbow": (3, 40), "wrist": (10, 60),
          "hip": (6, 70), "knee": (9, 100), "ankle": (4, 130), "heel": (2, 135),
          "foot_index": (12, 136)}
    x0, y0, x1, y1 = overlay.compute_crop(lm, 320, 240)
    assert x0 == 0 and y0 == 0
    assert x1 <= 320 and y1 <= 240


def test_render_keyframes_downscales_large_crop(tmp_path):
    p = tmp_path / "big.avi"
    w, h = 1280, 720
    vw = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"MJPG"), 30, (w, h))
    for i in range(8):
        vw.write(np.full((h, w, 3), 90, np.uint8))
    vw.release()
    lm = {k: [v[0] * 2, v[1] * 2 + 100] for k, v in LM.items()}   # 640x360基準の座標
    lm = {k: [v[0] / 2, v[1] / 2] for k, v in lm.items()}
    pose = {"frame_size": [640, 360],
            "key_frames": {"contact": {"orig_idx": 3, "sec": 0.1, "landmarks": lm}}}
    imgs = overlay.render_keyframes(str(p), pose)
    img = cv2.imdecode(np.frombuffer(imgs["contact"], np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[0] <= 640 and abs(img.shape[1] / img.shape[0] - 0.75) < 0.02


def test_fixed_crop_same_size_and_extent_inside():
    ext = [(100, 50), (110, 200), (60, 230)]   # 奥側の足が左下
    x0, y0, x1, y1 = overlay.compute_fixed_crop(ext, 105, 180, 1000, 800)
    assert abs((x1 - x0) - (y1 - y0) * 0.75) <= 1
    assert x0 <= 60 and x1 >= 110 and y0 <= 50 and y1 >= 230
    a = overlay.compute_fixed_crop([(500, 300), (500, 480)], 500, 180, 1000, 800)
    b = overlay.compute_fixed_crop([(480, 100), (520, 290)], 500, 180, 1000, 800)
    assert (a[2] - a[0], a[3] - a[1]) == (b[2] - b[0], b[3] - b[1])


def test_render_keyframes_aspect_and_far_foot_inside(tmp_path):
    p = tmp_path / "v.avi"
    _make_video(p)
    pose = _pose()
    pose["person_height_px"] = 100.0
    kfs = pose["key_frames"]
    kfs["swing"] = {"orig_idx": 20, "sec": 0.7,
                    "landmarks": {k: [v[0] * 0.6 + 60, v[1] * 0.6 + 30 - 20] for k, v in LM.items()}}
    for kf in kfs.values():
        if kf:
            kf["extent_points"] = [list(v) for v in kf["landmarks"].values()] + [[110, 190]]
    imgs = overlay.render_keyframes(str(p), pose)
    assert set(imgs) == {"contact", "toe_off_ext", "swing"}
    # 場面ごとの人物高で切り出すので画素サイズは場面で変わり得るが、縦横比は3:4で揃う（表示側で同じ大きさに並ぶ）
    for b in imgs.values():
        h, w = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR).shape[:2]
        assert h <= 240 and abs(w / h - 0.75) < 0.02


def test_frame_person_height():
    from src.overlay import frame_person_height
    lm = {"nose": [50.0, 20.0], "ear": [48.0, 22.0]}
    assert frame_person_height(lm, [[40.0, 100.0], [60.0, 120.0]]) == 100.0
    assert frame_person_height({"ear": [48.0, 20.0]}, [[40.0, 120.0]]) == 100.0   # 鼻が無ければ耳
    assert frame_person_height({}, [[40.0, 120.0]]) is None
    assert frame_person_height(lm, []) is None
    assert frame_person_height(lm, [[40.0, 10.0]]) is None   # 足が頭より上＝不正
