"""flex gap 대체 CSS 생성기 (오래된 Android WebView 대비).

flex 컨테이너의 gap 은 Chrome 84 부터 그려진다. Temi V2(Android 6) 웹뷰가 그보다 오래됐으면 요소 사이 간격이 0이 된다.
이 스크립트는 페이지 CSS에서 gap 을 쓰는 규칙을 찾아, 같은 간격을 자식 margin 으로 주는 규칙을 <이름>.nogap.css 로 만든다.

    S { display:flex; gap: 20px }                       →  S > * + * { margin-left: 20px; }
    S { display:flex; flex-direction:column; gap: 8px } →  S > * + * { margin-top: 8px; }
    S { display:grid; gap: 12px }                       →  S { grid-row-gap: 12px; grid-column-gap: 12px; }   (Chrome 57–65용 별칭)

web/shared/compat.js 가 gap 미지원(또는 ?flexgap=off) 일 때만 이 파일을 페이지 CSS "앞에" 넣는다.
?flexgap=off 에서는 html.force-nogap 규칙이 원래 gap 을 0으로 만들어, 최신 Chrome 에서 대체 CSS만으로 같은 화면이 나오는지 비교할 수 있다.

실행:   python3 poc/tools/gen_flexgap_fallback.py            # temi·parent styles.css → *.nogap.css 다시 만들기
        python3 poc/tools/gen_flexgap_fallback.py --check    # 최신인지 확인만 (다르면 종료 코드 1)
CSS를 고친 뒤에는 꼭 다시 실행한다 (check_webview_compat.py 가 --check 를 같이 돌린다).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = [ROOT / "web" / "temi" / "styles.css", ROOT / "web" / "parent" / "styles.css"]

# 자식 선택자는 "S > * + *" (특이도 = S). 이 파일이 페이지 CSS 앞에 들어가므로, 자식에 margin 을 직접 준 원래 규칙
# (예: margin-left:auto)과 특이도가 같거나 높으면 원래 규칙이 이긴다. :not([hidden]) 같은 걸 붙이면 특이도가 올라가 그 규칙을 덮으므로 쓰지 않는다.


def strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def split_top(text: str, sep: str) -> list[str]:
    """괄호·따옴표 밖의 sep 로 나눈다."""
    out, buf, depth, quote = [], [], 0, None
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == sep and depth == 0:
            out.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    out.append("".join(buf))
    return [x for x in (s.strip() for s in out) if x]


def parse_rules(css: str) -> tuple[list[tuple[str, str]], list[str]]:
    """최상위 (선택자, 선언 블록) 목록과 경고. @media/@keyframes 안은 건너뛰고, @media 안 gap 은 경고한다."""
    css = strip_comments(css)
    rules, warns = [], []
    i, n = 0, len(css)
    while i < n:
        j = css.find("{", i)
        semi = css.find(";", i)
        if j == -1:
            break
        if semi != -1 and semi < j and css[i:semi].strip().startswith("@"):
            i = semi + 1  # @import ...;
            continue
        sel = css[i:j].strip()
        depth, k = 1, j + 1
        while k < n and depth:
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
            k += 1
        body = css[j + 1:k - 1]
        if sel.startswith("@"):
            if sel.startswith("@media") and re.search(r"(^|[;{\s])(row-|column-)?gap\s*:", body):
                warns.append(f"{sel}: @media 안의 gap 은 대체 CSS 를 만들지 않음 (직접 처리)")
        else:
            rules.append((sel, body))
        i = k
    return rules, warns


def decls(body: str) -> dict[str, str]:
    out = {}
    for d in split_top(body, ";"):
        if ":" not in d:
            continue
        k, v = d.split(":", 1)
        out[k.strip().lower()] = v.replace("!important", "").strip()
    return out


LAYOUT_KEYS = ("display", "flex-direction", "flex-wrap")

# 자동으로 못 맞추는 경우의 손 규칙: 자식이 음수 margin 으로 gap 을 줄인 곳 등 (gap + 원래 margin = 최종 간격).
EXTRA_RULES = {
    "parent": [
        ("/* .list-row 의 gap 12px + .go 의 margin-left -6px = 6px */", ".list-row.noti-link > .go { margin-left: 6px !important; }"),
    ],
    "temi": [],
}

# 줄바꿈(flex-wrap) + gap 으로 만든 "격자"는 한 줄 칸 수를 알아야 정확히 대체할 수 있다. 선택자 → 한 줄 칸 수.
# (기본 선택자를 먼저, 변형 선택자를 뒤에 둔다. 칸 수를 모르는 줄바꿈은 컨테이너 음수 margin 근사치로 처리한다.)
WRAP_COLUMNS = {
    "temi": [(".greeting .moods", 3), (".qsel .cards.compact", 3), (".qsel .cards.compact.n4", 2)],
    "parent": [],
}


def _variants(sel: str) -> list[str]:
    """'.banner-on .supplies .srows.four' → 같은 요소를 가리킬 법한 더 일반적인 선택자들.
    조상 일부를 빼고(순서 유지) 끝 복합 선택자의 클래스를 줄인 조합을, 구체적인 것부터 돌려준다."""
    from itertools import combinations

    parts = sel.split(" ")
    head, last = parts[:-1], parts[-1]
    classes = re.findall(r"\.[\w-]+", last)
    tag = re.match(r"^[a-zA-Z][\w-]*", last)
    lasts = [last]
    for n in range(len(classes) - 1, 0, -1):
        for combo in combinations(classes, n):
            lasts.append((tag.group(0) if tag else "") + "".join(combo))
    heads = []
    for n in range(len(head), -1, -1):
        heads += [list(c) for c in combinations(head, n)]
    out = []
    for h in heads:
        for l2 in lasts:
            v = " ".join(h + [l2]).strip()
            if v and v not in out:
                out.append(v)
    return out


def _layout(sel: str, props: dict) -> dict:
    """display/flex-direction/flex-wrap: 같은 선택자 → 더 일반적인 선택자 순으로 찾는다 (예: .srows.four 는 .srows 의 column 을 따른다)."""
    found: dict = {}
    for v in _variants(sel):
        for k in LAYOUT_KEYS:
            if k not in found and k in props.get(v, {}):
                found[k] = props[v][k]
        if "display" in found:
            break
    return found


def _bang(container: str, side: str, props: dict, warns: list) -> str:
    """자식 규칙(예: '.quick-links .card { margin: 0 }')이 대체 margin 을 덮어쓰면 !important 를 붙인다.
    단, 그 컨테이너 아래에 margin: auto 를 쓰는 규칙이 있으면(오른쪽 밀기 등) 붙이지 않는다(auto 가 이겨야 하므로)."""
    clash, auto = [], False
    for sel, p in props.items():
        if not sel.startswith(container + " "):
            continue
        rest = sel[len(container) + 1:].strip().lstrip(">").strip()
        if " " in rest or ">" in rest or "+" in rest or "~" in rest:
            continue  # 손자 이하 요소는 대체 margin 대상이 아니다
        for k in ("margin", side):
            v = p.get(k)
            if v is None:
                continue
            if "auto" in v:
                auto = True
            else:
                clash.append(sel)
    if clash and not auto:
        warns.append(f"{container}: 자식 margin 규칙({clash[0]} 등)과 겹쳐 !important 로 대체")
        return " !important"
    return ""


def gen(css_path: Path) -> tuple[str, list[str]]:
    rules, warns = parse_rules(css_path.read_text(encoding="utf-8"))
    props: dict[str, dict[str, str]] = {}   # 선택자 하나 → 누적 속성 (같은 선택자는 뒤 규칙이 이김)
    order: list[str] = []
    for sel, body in rules:
        d = decls(body)
        for s in split_top(sel, ","):
            s = re.sub(r"\s+", " ", s)
            if s not in props:
                props[s] = {}
                order.append(s)
            props[s].update(d)
    wrap_cols = dict(WRAP_COLUMNS.get(css_path.parent.name, []))
    out = [f"/* 자동 생성: tools/gen_flexgap_fallback.py ← {css_path.name}. 직접 고치지 말 것.",
           " * gap 미지원 웹뷰(Chrome < 84)에서 web/shared/compat.js 가 페이지 CSS 앞에 넣는다. */", ""]
    for s in order:
        p = props[s]
        row = col = None
        if "gap" in p:
            parts = p["gap"].split()
            row, col = parts[0], (parts[1] if len(parts) > 1 else parts[0])
        row = p.get("row-gap", row)
        col = p.get("column-gap", col)
        if row is None and col is None:
            continue
        if all(v in (None, "0", "0px", "normal") for v in (row, col)):
            continue
        layout = _layout(s, props)
        display = layout.get("display", "")
        if "grid" in display:
            out.append(f"{s} {{ grid-row-gap: {row or 0}; grid-column-gap: {col or 0}; }}")
            continue
        if "flex" not in display:
            if "flex-direction" in layout or "flex-wrap" in layout:
                display = "flex"
            else:
                warns.append(f"{s}: display 를 못 찾음(같은·기본 선택자 모두) → flex 행으로 가정")
        direction = layout.get("flex-direction", "row").strip()
        wrap = layout.get("flex-wrap", "nowrap").strip()
        kids = f"{s} > * + *"
        if s in wrap_cols:
            continue  # 아래에서 칸 수로 정확히 처리
        if wrap.startswith("wrap"):
            # 줄바꿈 flex: 모든 자식에 오른쪽·아래 margin, 컨테이너는 그만큼 음수 margin
            out.append(f"{s} > * {{ margin-right: {col or 0}; margin-bottom: {row or 0}; }}")
            out.append(f"{s} {{ margin-right: -{col or 0}; margin-bottom: -{row or 0}; }}".replace("--", ""))
            warns.append(f"{s}: flex-wrap 대체는 근사치(컨테이너 음수 margin) — 화면 비교로 확인")
        elif direction.startswith("column"):
            side = "margin-bottom" if direction == "column-reverse" else "margin-top"
            if row not in (None, "0", "0px", "normal"):
                out.append(f"{kids} {{ {side}: {row}{_bang(s, side, props, warns)}; }}")
        else:
            side = "margin-right" if direction == "row-reverse" else "margin-left"
            if col not in (None, "0", "0px", "normal"):
                out.append(f"{kids} {{ {side}: {col}{_bang(s, side, props, warns)}; }}")
        out.append(f"html.force-nogap {s} {{ row-gap: 0 !important; column-gap: 0 !important; }}")
    for s, k in WRAP_COLUMNS.get(css_path.parent.name, []):
        gp = next((props[v] for v in _variants(s) if v in props and any(g in props[v] for g in ("gap", "row-gap", "column-gap"))), None)
        if not gp:
            warns.append(f"{s}: 줄바꿈 격자인데 gap 을 못 찾음")
            continue
        parts = gp.get("gap", "0").split()
        row = gp.get("row-gap", parts[0])
        col = gp.get("column-gap", parts[1] if len(parts) > 1 else parts[0])
        out.append(f"/* {s}: 줄바꿈 격자 {k}칸 · gap {row} {col} */")
        out.append(f"{s} > * {{ margin-left: 0; margin-right: 0; margin-top: 0; }}")
        out.append(f"{s} > *:not(:nth-child({k}n)) {{ margin-right: {col}; }}")
        out.append(f"{s} > *:nth-child(n+{k + 1}) {{ margin-top: {row}; }}")
        out.append(f"html.force-nogap {s} {{ row-gap: 0 !important; column-gap: 0 !important; }}")
    for comment, rule in EXTRA_RULES.get(css_path.parent.name, []):
        out.append(comment)
        out.append(rule)
    return "\n".join(out) + "\n", warns


def main() -> int:
    check = "--check" in sys.argv
    stale = 0
    for css in TARGETS:
        if not css.exists():
            continue
        text, warns = gen(css)
        dst = css.with_name(css.stem + ".nogap.css")
        if check:
            if not dst.exists() or dst.read_text(encoding="utf-8") != text:
                print(f"STALE {dst.relative_to(ROOT)} — gen_flexgap_fallback.py 를 다시 실행하세요")
                stale += 1
        else:
            dst.write_text(text, encoding="utf-8")
            n = sum(1 for line in text.splitlines() if "force-nogap" in line)
            print(f"wrote {dst.relative_to(ROOT)} · gap 규칙 {n}개")
        for w in warns:
            print(f"  warn {css.name}: {w}")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
