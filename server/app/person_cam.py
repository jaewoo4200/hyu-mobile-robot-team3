"""카메라 사람 인식 (SPEC 17) — Pi 웹캠이 올린 프레임에서 사람(얼굴·몸)을 찾는다.

Temi 자체 사람 감지는 실기기에서 켜지지 않아(isDetectionModeOn()=false, 2026-11-10) 귀가 맞이를 사람이 시뮬레이터로
시작해야 했다. 이미 서버로 들어오는 웹캠 프레임(POST /api/camera/frame)을 노트북에서 분석해 사람이 나타나면
`svc_camera_person {present:true}` 를 보내고, 서버는 그것을 '앞에 아이가 있음'(대화 지표, LLM 맥락 child_in_view)으로만 쓴다.
귀가 맞이는 현관문으로만 시작한다 (2026-12-18 사용자 결정 — 예전에는 대기 중이면 귀가 맞이를 시작했다).

- 검출기: OpenCV 4.x 내장 모델만 쓴다(추가 다운로드 없음) — Haar 정면·옆얼굴, HOG 사람(몸 전체).
  OpenCV 5 에는 이 내장 모델이 없다 → requirements 는 `opencv-python-headless<5`. cv2 가 없으면 꺼진다(서버는 그대로 돈다).
- 깜빡임 막기: 연속 PRESENT_AFTER 프레임에서 보여야 '있음', ABSENT_AFTER_SEC 동안 안 보여야 '없음'.
- 사람이 누구인지는 알아내지 않는다(얼굴 인식 아님). 프레임은 메모리에만 있고 파일·LLM 으로 보내지 않는다.
- env CAMERA_PERSON=off 로 끈다(테스트는 끔).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger("temiquest.person_cam")

DETECT_INTERVAL_SEC = 0.7      # 이 간격으로 최신 프레임을 본다
FRAME_MAX_AGE_SEC = 3.0        # 이보다 오래된 프레임은 보지 않는다(웹캠이 멈춤)
PRESENT_AFTER = 3              # 연속 이만큼의 프레임에서 보이면 '있음' (약 2초)
ABSENT_AFTER_SEC = 15.0        # 이만큼 안 보이면 '없음'
FACE_MIN_PX = 40               # 640 폭 기준 얼굴 최소 크기 (약 3 m 안)
HOG_WIDTH = 320                # HOG 는 줄인 영상에서 (속도)
HOG_MIN_WEIGHT = 0.5           # HOG 점수 하한 (빈 교실 배경 오검출을 줄이려고)
OFF_VALUES = ("off", "0", "false", "no")


@dataclass
class Detection:
    """한 프레임의 결과. boxes 는 원본 프레임 좌표 [{kind, x, y, w, h}]."""
    faces: int = 0
    bodies: int = 0
    width: int = 0
    height: int = 0
    boxes: list = field(default_factory=list)

    @property
    def hit(self) -> bool:
        return self.faces > 0 or self.bodies > 0

    def as_dict(self) -> dict:
        return {"hit": self.hit, "faces": self.faces, "bodies": self.bodies, "width": self.width, "height": self.height,
                "boxes": list(self.boxes)}


class PersonDetector:
    """OpenCV 내장 검출기. 만들 때 cv2 를 불러오고, 못 쓰면 available=False 와 이유(reason)."""

    def __init__(self) -> None:
        self.available = False
        self.reason = ""
        self._cv2: Any = None
        try:
            import cv2  # 선택 의존성 — 없으면 사람 인식만 꺼진다
            data = getattr(getattr(cv2, "data", None), "haarcascades", "")
            face = cv2.CascadeClassifier(data + "haarcascade_frontalface_alt2.xml") if data else None
            profile = cv2.CascadeClassifier(data + "haarcascade_profileface.xml") if data else None
            if face is None or face.empty() or not hasattr(cv2, "HOGDescriptor_getDefaultPeopleDetector"):
                self.reason = f"OpenCV {cv2.__version__} 에 내장 검출기가 없어요 (opencv-python-headless<5 필요)"
                return
            hog = cv2.HOGDescriptor()
            hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
            self._cv2, self._face, self._profile, self._hog = cv2, face, profile, hog
            self.available = True
        except Exception as e:  # ImportError 등
            self.reason = f"OpenCV 를 못 불러왔어요: {type(e).__name__}"

    def detect(self, jpeg: bytes) -> Optional[Detection]:
        """JPEG 한 장 → Detection. 디코딩에 실패하면 None."""
        if not self.available or not jpeg:
            return None
        cv2 = self._cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        h, w = img.shape[:2]
        scale = 640.0 / w if w > 640 else 1.0
        work = cv2.resize(img, (int(w * scale), int(h * scale))) if scale != 1.0 else img
        gray = cv2.equalizeHist(cv2.cvtColor(work, cv2.COLOR_BGR2GRAY))
        boxes: list = []
        faces = list(self._face.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(FACE_MIN_PX, FACE_MIN_PX)))
        if not faces and self._profile is not None and not self._profile.empty():
            faces = list(self._profile.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(FACE_MIN_PX, FACE_MIN_PX)))
        for (x, y, fw, fh) in faces:
            boxes.append(_box("face", x, y, fw, fh, scale))
        hs = HOG_WIDTH / float(work.shape[1])
        small = cv2.resize(work, (HOG_WIDTH, int(work.shape[0] * hs)))
        rects, weights = self._hog.detectMultiScale(small, winStride=(8, 8), padding=(8, 8), scale=1.05)
        bodies = 0
        for (x, y, bw, bh), wt in zip(rects, np.ravel(weights) if len(weights) else []):
            if float(wt) < HOG_MIN_WEIGHT:
                continue
            bodies += 1
            boxes.append(_box("body", x, y, bw, bh, scale * hs))
        return Detection(faces=len(faces), bodies=bodies, width=w, height=h, boxes=boxes)

    def annotate(self, jpeg: bytes, det: Optional[Detection]) -> Optional[bytes]:
        """검출 상자를 그린 JPEG (시뮬레이터에서 맞춰 보기용)."""
        if not self.available or not jpeg:
            return None
        cv2 = self._cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        for b in (det.boxes if det else []):
            color = (0, 200, 0) if b["kind"] == "face" else (0, 0, 255)
            cv2.rectangle(img, (b["x"], b["y"]), (b["x"] + b["w"], b["y"] + b["h"]), color, 2)
        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        return buf.tobytes() if ok else None


def _box(kind: str, x: Any, y: Any, w: Any, h: Any, scale: float) -> dict:
    inv = 1.0 / scale if scale else 1.0
    return {"kind": kind, "x": int(x * inv), "y": int(y * inv), "w": int(w * inv), "h": int(h * inv)}


class PersonTracker:
    """프레임별 검출을 '있음/없음'으로 바꾼다. feed() 가 상태가 바뀔 때만 새 값(True/False)을, 아니면 None 을 돌려준다."""

    def __init__(self, present_after: int = PRESENT_AFTER, absent_after_sec: float = ABSENT_AFTER_SEC) -> None:
        self.present_after = present_after
        self.absent_after_sec = absent_after_sec
        self.present = False
        self.streak = 0
        self.last_hit_at: Optional[float] = None

    def feed(self, hit: bool, now: float) -> Optional[bool]:
        if hit:
            self.streak += 1
            self.last_hit_at = now
            if not self.present and self.streak >= self.present_after:
                self.present = True
                return True
            return None
        self.streak = 0
        if self.present and (self.last_hit_at is None or now - self.last_hit_at >= self.absent_after_sec):
            self.present = False
            return False
        return None

    def stale(self, now: float) -> Optional[bool]:
        """프레임이 끊겼을 때(웹캠 멈춤): 있음이었으면 ABSENT_AFTER_SEC 뒤 없음으로."""
        self.streak = 0
        return self.feed(False, now) if self.present else None


def make_detector() -> Optional[PersonDetector]:
    """env CAMERA_PERSON=off 면 None. 켜져 있으면 검출기(쓸 수 없으면 available=False)."""
    if (os.getenv("CAMERA_PERSON") or "on").strip().lower() in OFF_VALUES:
        return None
    det = PersonDetector()
    if not det.available:
        logger.warning("카메라 사람 인식 꺼짐: %s", det.reason)
    return det
