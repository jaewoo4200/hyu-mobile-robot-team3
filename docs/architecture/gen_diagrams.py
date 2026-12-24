"""발표용 구성도 6장을 만든다 (1920x1080, 1.5배 PNG, 2026-12-18 최종 구성 기준).

실행: server/.venv/bin/python docs/architecture/gen_diagrams.py [출력폴더]
필요: Google Chrome(macOS 기본 경로), 인터넷(Pretendard 글꼴). 3번 그림은 docs/screenshots/2026-12-19/ 화면 캡처를 쓴다.
"""
import base64
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
SHOTS = HERE.parent / "screenshots" / "2026-12-19"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
W, H = 1920, 1080
INK, SUB, LINE = "#1B1B1B", "#5B5B5B", "#4B4B4B"
#        채움       테두리     제목
KIND = {
    "server": ("#FFF1E4", "#FF7B10", "#A84600"),
    "robot": ("#EAF2FF", "#2F6FED", "#1B4BB0"),
    "board": ("#E9F8EE", "#1E9E4A", "#136B31"),
    "people": ("#F5EDFF", "#8B3FE0", "#6224A8"),
    "cloud": ("#F1F1F1", "#7A7A7A", "#3A3A3A"),
    "plain": ("#FFFFFF", "#CFCFCF", INK),
    "danger": ("#FFECEC", "#E23B3B", "#A31919"),
}
ARROWS = (LINE, "#FF7B10", "#2F6FED", "#1E9E4A", "#8B3FE0", "#7A7A7A", "#E23B3B", "#CFCFCF")


class Canvas:
    def __init__(self, title: str, sub: str):
        markers = "".join(
            f'<marker id="a{c[1:]}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" '
            f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>' for c in ARROWS)
        self.parts = [f'<rect width="{W}" height="{H}" fill="#FFFFFF"/><defs>{markers}</defs>']
        self.text(60, 72, title, 44, 800)
        self.text(60, 114, sub, 24, 500, SUB)

    def text(self, x, y, s, size=22, weight=500, color=INK, anchor="start", halo=False):
        h = ' paint-order="stroke" stroke="#FFFFFF" stroke-width="8" stroke-linejoin="round"' if halo else ""
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}" '
                          f'text-anchor="{anchor}"{h}>{escape(s)}</text>')

    def rect(self, x, y, w, h, fill, stroke="none", r=18, dash=False, sw=2.5):
        d = ' stroke-dasharray="10 8"' if dash else ""
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{d}/>')

    def box(self, x, y, w, h, kind, title="", lines=(), tsize=28, lsize=21, r=18, gap=10):
        fill, stroke, tcol = KIND[kind]
        self.rect(x, y, w, h, fill, stroke, r)
        yy = y + tsize + 12
        if title:
            self.text(x + 22, yy, title, tsize, 800, tcol)
            yy += lsize + gap + 4
        for ln in lines:
            self.text(x + 22, yy, ln.lstrip("!"), lsize, 700 if ln.startswith("!") else 500, "#2B2B2B")
            yy += lsize + gap

    def arrow(self, pts, color=LINE, both=False, dash=False, width=3):
        d = "M" + " L".join(f"{x},{y}" for x, y in pts)
        m = f"url(#a{color[1:]})"
        self.parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round" marker-end="{m}"'
                          + (f' marker-start="{m}"' if both else "") + (' stroke-dasharray="10 8"' if dash else "") + "/>")

    def label(self, x, y, s, color=LINE, size=20, anchor="middle"):
        self.text(x, y, s, size, 700, color, anchor, halo=True)

    def image(self, x, y, w, h, path: Path, stroke="#CFCFCF"):
        data = base64.b64encode(path.read_bytes()).decode()
        key = f"c{int(x)}_{int(y)}"
        self.parts.append(f'<clipPath id="{key}"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14"/></clipPath>'
                          f'<image x="{x}" y="{y}" width="{w}" height="{h}" preserveAspectRatio="xMidYMin slice" '
                          f'clip-path="url(#{key})" href="data:image/png;base64,{data}"/>')
        self.rect(x, y, w, h, "none", stroke, 14, sw=3)

    def svg(self) -> str:
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
                "font-family=\"Pretendard,'Apple SD Gothic Neo',sans-serif\">" + "".join(self.parts) + "</svg>")


def overview() -> Canvas:
    c = Canvas("전체 구성도", "모든 기기가 맥북 서버 한 대로 모이고, 서버가 판단해서 Temi와 화면에 알려 준다")
    c.box(60, 160, 420, 124, "cloud", "Open-Meteo", ["바깥 날씨와 미세먼지"], 26)
    c.box(690, 160, 520, 124, "cloud", "Anthropic 서버 (Claude)", ["말뜻 이해 · 책 표지 읽기 · 퀴즈"], 26)
    c.box(1400, 160, 456, 124, "cloud", "temi 영상통화 서비스", ["Temi와 부모 휴대폰을 이어 줌"], 26)
    c.box(690, 400, 520, 440, "server", "맥북 서버", [], 34)
    c.text(892, 446, "Python · FastAPI", 23, 600, "#A84600")
    for i, (t, s) in enumerate([("상태를 한 곳에 모으기", "지금 단계, 점수, 할 일"), ("규칙으로 바로 판단", "안전, 점수, 게임 승패"),
                                ("AI에게 물어보기", "답은 허용된 행동만 실행"), ("화면과 영상 보내기", "Temi 화면, 부모 앱, 카메라")]):
        c.box(714, 474 + i * 89, 472, 79, "plain", t, [s], 22, 19, 12, 4)
    c.box(60, 350, 420, 110, "board", "현관문 · D1 보드", ["자석 문 센서"], 26)
    c.box(60, 484, 420, 170, "board", "주방 · D1 보드", ["자석 문 센서", "미세먼지 센서 PM2008M", "온습도 센서 SHT31"], 26)
    c.box(60, 678, 420, 140, "board", "장난감 상자 3개 · ESP32 3대", ["RFID 리더 RC522", "인형에 붙인 태그를 읽음"], 26)
    for y, s in ((405, "Wi-Fi · HTTP"), (569, "공기는 3초마다"), (748, "태그가 바뀔 때")):
        c.arrow([(484, y), (686, y)], "#1E9E4A")
        c.label(584, y - 14, s, "#136B31")
    c.rect(1376, 330, 504, 510, "none", "#2F6FED", 24, True)
    c.label(1760, 338, "로봇에 달린 것", "#1B4BB0", 21)
    c.box(1400, 356, 456, 172, "robot", "Temi V2 로봇", ["Android 앱 (Java · Temi SDK)", "+ 서버가 보내는 웹 화면", "말하기 · 듣기 · 이동 · 통화"], 28)
    c.box(1400, 546, 456, 172, "robot", "라즈베리파이 4", ["USB 웹캠", "가위바위보 손 (서보모터)", "UPS 배터리"], 28)
    c.box(1400, 736, 456, 88, "board", "Nano 33 IoT", ["충격 센서"], 24, 20, gap=2)
    c.arrow([(1214, 442), (1396, 442)], "#2F6FED", both=True)
    c.label(1305, 428, "WebSocket", "#1B4BB0")
    c.arrow([(1396, 606), (1214, 606)], "#2F6FED")
    c.label(1305, 592, "영상 · HTTP", "#1B4BB0")
    c.arrow([(1214, 680), (1396, 680)], "#2F6FED")
    c.label(1298, 666, "손 · WebSocket", "#1B4BB0", 18)
    c.arrow([(1396, 782), (1214, 782)], "#1E9E4A")
    c.label(1305, 768, "충격 · HTTP", "#136B31")
    c.arrow([(950, 396), (950, 288)], "#7A7A7A", both=True)
    c.label(966, 350, "인터넷 · HTTPS", "#3A3A3A", anchor="start")
    c.arrow([(484, 224), (590, 224), (590, 330), (760, 330), (760, 396)], "#7A7A7A")
    c.arrow([(1560, 352), (1560, 288)], "#7A7A7A", both=True)
    c.box(1400, 888, 456, 136, "people", "부모 휴대폰", ["부모 앱 (웹) · 확인, 승인, 조종", "temi 앱 · 영상통화 받기"], 28)
    c.arrow([(1080, 844), (1080, 956), (1396, 956)], "#8B3FE0", both=True)
    c.label(1238, 942, "WebSocket", "#6224A8")
    c.arrow([(1860, 224), (1900, 224), (1900, 990), (1860, 990)], "#7A7A7A", both=True)
    c.box(60, 888, 200, 136, "board", "Tapo 플러그", ["2개"], 24, 21)
    c.box(310, 888, 240, 136, "cloud", "스마트싱스", ["자동 실행 규칙"], 24, 21)
    c.box(600, 888, 220, 136, "plain", "공기청정기", ["켜기 · 끄기"], 24, 21)
    c.arrow([(264, 956), (306, 956)], "#7A7A7A")
    c.arrow([(554, 956), (596, 956)], "#7A7A7A")
    c.arrow([(760, 844), (760, 864), (155, 864), (155, 884)], "#1E9E4A")
    c.label(450, 856, "공기가 나쁘면 플러그를 켬", "#136B31")
    return c


def loop() -> Canvas:
    c = Canvas("보고 듣고, 판단하고, 움직인다", "급하고 틀리면 안 되는 일은 규칙이, 사람 말과 사진은 AI가 맡는다")
    for x, w, t, k in ((60, 420, "보고 듣기 (센서)", "board"), (560, 800, "판단하기 (맥북 서버)", "server"), (1440, 420, "움직이기 (Temi)", "robot")):
        c.rect(x, 146, w, 60, KIND[k][1], r=30)
        c.text(x + w / 2, 186, t, 28, 800, "#FFFFFF", "middle")
    rows = [
        ("주방문이 열림", "자석 문 센서", "규칙", "위험 구역이니 하던 일을 바로 멈춘다", None, "주방 앞으로 이동", "“거기는 위험해! 이쪽으로 와 줘.”"),
        ("Temi를 때림", "충격 센서", "규칙", "얼마나 센지, 몇 번째인지 본다", None, "한 걸음 물러나서", "“혹시 화났어?”"),
        ("인형을 상자에 넣음", "RFID 태그", "규칙", "제집이 맞는지 확인하고 점수를 준다", None, "다음 상자로 이동", "틀리면 맞는 상자로 안내"),
        ("“거실로 가”라고 말함", "Temi 마이크", "AI", "Claude가 말뜻을 고른다", "갈 수 있는 곳인지 서버가 검사", "거실로 이동", "목록에 없는 곳은 안 감"),
        ("책 표지를 보여 줌", "라즈베리파이 웹캠", "AI", "Claude가 제목을 읽는다", "집에 있는 책인지 서버가 확인", "퀴즈 시작", "못 읽으면 제목을 물어봄"),
        ("“게임하고 싶어서 하기 싫어”", "Temi 마이크", "AI", "Claude가 이유를 나눈다", "정해 둔 행동 중에서만 고름", "이유에 맞게 다시 제안", "조금만 하기, 쉬기, 같이 고르기"),
    ]
    y = 228
    for title, sensor, who, think, check, act, say in rows:
        ai = who == "AI"
        c.box(60, y, 420, 108, "board", title, [sensor], 26 if len(title) < 14 else 24, 21)
        c.box(560, y, 800, 108, "server" if ai else "plain")
        c.rect(582, y + 30, 96, 48, "#FF7B10" if ai else INK, r=24)
        c.text(630, y + 63, who, 25, 800, "#FFFFFF", "middle")
        c.text(704, y + (47 if check else 63), think, 25, 700)
        if check:
            c.text(704, y + 83, "→ " + check, 22, 600, "#A84600")
        c.box(1440, y, 420, 108, "robot", act, [say], 26, 21)
        c.arrow([(484, y + 54), (556, y + 54)])
        c.arrow([(1364, y + 54), (1436, y + 54)])
        y += 122
    c.arrow([(1650, 950), (1650, 1010), (270, 1010), (270, 950)], "#FF7B10", width=5)
    c.label(960, 1052, "도착했는지, 넣었는지, 맞게 답했는지 다시 확인하고 다음 행동을 정한다", "#A84600", 26)
    return c


def flow() -> Canvas:
    c = Canvas("시연 흐름도", "집에 온 순간부터 보상까지, 실제 화면으로 보는 순서")
    steps = [("현관문이 열림", "문 센서 → Temi가 마중", "temi-02-greeting.png"), ("내일 준비물", "알림장 사진이나 말을 AI가 정리", "temi-04-supplies-check.png"),
             ("오늘의 퀘스트", "말이나 버튼으로 고름", "temi-05-quest-select.png"), ("장난감 구조대", "RFID로 제집 확인", "temi-08-toy-2of3.png"),
             ("독서 퀴즈", "AI가 표지를 읽고 문제를 냄", "temi-11-quiz-choice.png"), ("미션 클리어", "목표 60점을 넘음", "temi-14-mission-clear.png"),
             ("부모 승인", "휴대폰에서 승인 → 보상", "parent-07-approval.png")]
    w, h, gx = 400, 250, 60
    for i, (t, s, img) in enumerate(steps):
        row, col = divmod(i, 4)
        x, y = 70 + col * (w + gx), 150 + row * 372
        c.image(x, y, w, h, SHOTS / img, "#FF7B10")
        c.parts.append(f'<circle cx="{x + 20}" cy="{y + h + 29}" r="20" fill="#FF7B10"/>')
        c.text(x + 20, y + h + 38, str(i + 1), 25, 800, "#FFFFFF", "middle")
        c.text(x + 52, y + h + 38, t, 28, 800)
        c.text(x, y + h + 70, s, 22, 500, SUB)
        if col < 3 and i < len(steps) - 1:
            c.arrow([(x + w + 8, y + h / 2), (x + w + gx - 8, y + h / 2)], "#FF7B10", width=5)
    c.arrow([(1854, 275), (1890, 275), (1890, 497), (270, 497), (270, 514)], "#FF7B10", width=5)
    c.box(1450, 522, 400, 320, "danger", "언제든 끼어드는 일", ["주방문이 열리면 위험 안내", "때리면 물러나서 물어보기", "“살려 주세요” 두 번 (모의 112)", "누가 오면 부모에게 묻기", "하기 싫다면 이유 묻기"], 27, 22, gap=20)
    for i, (t, img) in enumerate([("주방문", "temi-19-kitchen.png"), ("충격", "temi-20-impact.png"), ("안전 단어 (모의 112)", "temi-21-112.png"),
                                  ("하기 싫어", "temi-16-refusal.png"), ("가위바위보", "temi-18-rps.png"), ("영상통화", "temi-22-call.png")]):
        x = 70 + i * 309.6
        c.image(x, 880, 232, 145, SHOTS / img)
        c.text(x + 116, 1056, t, 22, 700, INK, "middle")
    return c


def server() -> Canvas:
    c = Canvas("맥북 서버 안의 코드 구조", "명령 하나가 들어와서 나가기까지. 상태는 state.py의 한 길로만 바뀐다")
    c.box(60, 160, 330, 250, "board", "들어오는 명령", ["센서 보드 (HTTP)", "Temi 화면 (WebSocket)", "부모 앱 (WebSocket)", "시뮬레이터"], 27, 22, gap=14)
    c.box(470, 160, 330, 250, "server", "main.py", ["!문지기", "허용된 명령인지 검사", "줄을 세워 한 번에", "하나씩 처리"], 30, 22, gap=14)
    c.box(880, 160, 400, 250, "server", "state.py", ["!두뇌 (상태 기계)", "명령 103개를 처리", "지금 단계와 점수를 바꾸고", "할 말과 움직임을 정한다"], 30, 22, gap=14)
    c.box(1360, 160, 500, 250, "robot", "나가는 결과", ["상태 전체 → 모든 화면", "로봇 동작 → Temi, 서보 손", "할 말 → Temi 목소리", "알림 → 부모 앱"], 27, 22, gap=14)
    for a, b in ((394, 466), (804, 876), (1284, 1356)):
        c.arrow([(a, 285), (b, 285)], width=4)
    c.box(880, 510, 400, 150, "cloud", "llm.py → Claude", ["기다리는 동안에도 센서와", "안전 규칙은 계속 돈다"], 28, 22)
    c.arrow([(1180, 414), (1180, 506)], "#FF7B10", width=4)
    c.label(1196, 468, "물어볼 것", "#A84600", 22, "start")
    c.arrow([(876, 585), (635, 585), (635, 414)], "#FF7B10", width=4)
    c.text(440, 628, "AI의 답도 명령으로 들어와 다시 검사받는다", 22, 700, "#A84600")
    c.box(1360, 510, 500, 150, "plain", "AI가 안 될 때", ["15초 안에 답이 없거나 형식이 틀리면", "미리 만든 규칙 답으로 이어 간다"], 27, 22)
    c.arrow([(1284, 585), (1356, 585)], "#7A7A7A", dash=True)
    c.text(60, 728, "함께 쓰는 기능별 파일 (server/app)", 28, 800)
    mods = [("안전", "rules.py", "주방문 · 충격 · 안전 단어"), ("말 알아듣기", "intents.py", "멈춰 · 돌아봐 · 갈 수 있는 곳"), ("책과 퀴즈", "book_catalog.py · quiz_options.py", "책 목록 · 보기 문제"),
            ("점수와 보상", "scoring.py", "정답 · 구조 · 보너스"), ("방 공기", "room_air.py · plug.py", "등급 판단 · 플러그"), ("통화와 조종", "remote_call.py · drive.py", "영상통화 · 방향키"),
            ("놀이", "game.py", "가위바위보 · 묵찌빠"), ("현관 확인", "door_visitor.py", "누가 왔는지 부모에게 묻기"), ("카메라", "vision.py · person_cam.py", "표지 맞추기 · 사람 찾기"),
            ("기록", "eventlog.py", "무슨 일이 있었는지 남김")]
    for i, (t, f, s) in enumerate(mods):
        row, col = divmod(i, 5)
        c.box(60 + col * 364, 754 + row * 146, 344, 130, "plain", t, [f, s], 24, 18, 14, 10)
    return c


def sequence(title, sub, lanes, steps, note) -> Canvas:
    c = Canvas(title, sub)
    n = len(lanes)
    xs = [200 + i * ((W - 400) / (n - 1)) for i in range(n)]
    for x, (name, kind) in zip(xs, lanes):
        fill, stroke, tcol = KIND[kind]
        c.parts.append(f'<line x1="{x}" y1="216" x2="{x}" y2="985" stroke="{stroke}" stroke-width="3" stroke-dasharray="4 8"/>')
        c.rect(x - 145, 152, 290, 64, fill, stroke, 16)
        c.text(x, 193, name, 25, 800, tcol, "middle")
    y, dy = 278, (968 - 278) / max(1, len(steps) - 1)
    for a, b, text, kind in steps:
        fill, color, _ = KIND[kind]
        color = LINE if kind == "plain" else color
        if a == b:
            half = 11.5 * len(text) + 36
            c.rect(xs[a] - half, y - 30, 2 * half, 48, fill, color, 24)
            c.text(xs[a], y + 3, text, 23, 700, INK, "middle")
        else:
            s = 1 if b > a else -1
            c.arrow([(xs[a] + 8 * s, y), (xs[b] - 8 * s, y)], color, width=4)
            c.label((xs[a] + xs[b]) / 2, y - 13, text, INK, 23)
        y += dy
    c.text(60, 1046, note, 24, 600, SUB)
    return c


def toy() -> Canvas:
    return sequence(
        "장난감 구조대 진행 순서", "인형을 상자에 넣으면 Temi와 부모 앱이 바로 바뀐다",
        [("아이", "plain"), ("상자 (ESP32)", "board"), ("맥북 서버", "server"), ("Temi", "robot"), ("부모 앱", "people")],
        [(2, 3, "1번 상자로 가", "server"), (3, 0, "“여기가 벨리곰 집이야! 벨리곰을 넣어 줘.”", "robot"), (0, 1, "벨리곰을 넣음", "plain"),
         (1, 2, "태그 번호", "board"), (2, 2, "제집이 맞나? 맞으면 +10점", "server"), (2, 4, "1/3 구조, 10점", "server"),
         (2, 3, "칭찬하고 2번 상자로 가", "server"), (0, 1, "오리를 3번에 잘못 넣음", "plain"), (1, 2, "태그 번호", "board"),
         (2, 3, "제집을 다시 알려 줘", "server"), (3, 0, "“오리 집은 2번 상자야. 여기로 옮겨 줄래?”", "robot")],
        "판단은 모두 규칙이라 AI를 기다리지 않는다. 인형을 다시 꺼내면 바로 알아채고, 하던 인형을 마친 뒤 그 상자로 다시 안내한다.")


def book() -> Canvas:
    return sequence(
        "독서 퀴즈 진행 순서", "AI는 세 가지 일을 한다: 표지 읽기, 질문 문장 고르기, 자유롭게 말한 답 채점하기",
        [("아이", "plain"), ("라즈베리파이 웹캠", "robot"), ("맥북 서버", "server"), ("Claude (AI)", "cloud"), ("Temi", "robot")],
        [(0, 1, "다 읽고 표지를 보여 줌", "plain"), (1, 2, "카메라 사진", "robot"), (2, 3, "이 표지 제목이 뭐야?", "server"),
         (3, 2, "『구름빵』, 확신 0.97", "cloud"), (2, 2, "집에 있는 책이 맞나?", "server"), (2, 3, "나이에 맞는 질문 문장을 골라 줘", "server"),
         (3, 2, "고른 문장 3개", "cloud"), (2, 4, "보기 문제를 읽어 줘", "server"), (4, 0, "“보기에서 골라서 읽어 줘!”", "robot"),
         (0, 2, "보기를 소리 내어 읽음 → 규칙으로 바로 채점", "plain"), (2, 3, "보기에 없는 말이면 뜻으로 채점", "server")],
        "처음 틀리면 힌트, 두 번째는 다시 읽기. 표지를 계속 못 읽으면 제목을 물어보고, 그래도 안 되면 버튼으로 넘어간다.")


DIAGRAMS = {"01-overview": overview, "02-sense-think-act": loop, "03-demo-flow": flow,
            "04-server-code": server, "05-sequence-toy": toy, "06-sequence-book": book}


def render(name: str) -> str:
    html = ('<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/pretendard@1.3.9/dist/web/static/pretendard.min.css">'
            f"<style>body{{margin:0}}</style>{DIAGRAMS[name]().svg()}")
    with tempfile.TemporaryDirectory() as d:
        page = Path(d) / "p.html"
        page.write_text(html, encoding="utf-8")
        subprocess.run([CHROME, "--headless=new", "--hide-scrollbars", "--force-device-scale-factor=1.5", f"--window-size={W},{H}",
                        "--virtual-time-budget=8000", f"--user-data-dir={d}/prof", f"--screenshot={OUT / (name + '.png')}", page.as_uri()],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
    return name


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for done in pool.map(render, DIAGRAMS):
            print("그림", done)
