"""오래된 Android WebView(Temi V2) 호환 검사.

목표 하한: Chrome 51 (2016). 그 위에서 화면이 깨지지 않게 하는 규칙을 정적으로 검사한다.
- CSS 변수(49+)·flex(29+)·ES2015 문법(화살표·const·템플릿 문자열·구조 분해, 49~51+)은 허용.
- flex gap 은 허용하되 tools/gen_flexgap_fallback.py 의 대체 CSS 가 최신이어야 한다.
- 그보다 새 기능은 오류로 보고한다. 진짜 오래된 엔진에서 돌려 본 것은 아니다(정적 검사 + 최신 Chrome 의 ?flexgap=off 비교).

실행:  python3 poc/tools/check_webview_compat.py          # 오류 있으면 종료 코드 1
범위:  web/temi/**, web/shared/** (Temi 웹뷰), web/parent/** (휴대폰 — 같은 규칙, 경고만). web/sim 은 노트북 전용이라 제외.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
STRICT = [WEB / "temi", WEB / "shared"]
LENIENT = [WEB / "parent"]
SKIP_FILES = {"styles.nogap.css"}

# (정규식, 설명) — CSS 파일과 JS 안의 인라인 스타일 문자열에 모두 적용
CSS_RULES = [
    (r"(?<![-\w])inset\s*:", "inset: (Chrome 87) → top/right/bottom/left"),
    (r"place-(items|content|self)\s*:", "place-* (Chrome 59) → align-items/justify-content"),
    (r"display\s*:\s*(inline-)?grid", "CSS grid (Chrome 57) → flex"),
    (r"aspect-ratio\s*:", "aspect-ratio (Chrome 88)"),
    (r"(?<![.\w])(clamp|min|max)\(", "clamp()/min()/max() (Chrome 79)"),
    (r":(is|where|has)\(", ":is/:where/:has (Chrome 88+)"),
    (r"#[0-9a-fA-F]{8}\b|#[0-9a-fA-F]{4}\b(?![-\w])", "8·4자리 hex 색 (Chrome 62)"),
    (r"rgba?\(\s*\d+\s+\d+\s+\d+", "공백 구분 rgb() (Chrome 65)"),
    (r"(?<![-\w])(translate|scale|rotate)\s*:", "개별 transform 속성 (Chrome 104)"),
    (r"\b\d+(dvh|svh|lvh|dvw)\b", "dvh/svh (Chrome 108)"),
    (r"position\s*:\s*sticky", "position: sticky (Chrome 56)"),
    (r"@(container|layer)\b", "@container/@layer"),
    (r"color-mix\(", "color-mix()"),
    (r"(?<![-\w])gap\s*:\s*[^;]*;[^}]*display\s*:\s*grid|display\s*:\s*grid[^}]*(?<![-\w])gap\s*:", "grid gap (Chrome 66) — grid 를 쓰지 말 것"),
]
JS_RULES = [
    (r"\?\.(?=[A-Za-z_$\[(])", "옵셔널 체이닝 ?. (Chrome 80)"),
    (r"\?\?", "?? (Chrome 80)"),
    (r"(?<![*/])\*\*(?![*/=])", "** 거듭제곱 (Chrome 52)"),
    (r"\{\s*\.\.\.|,\s*\.\.\.[A-Za-z_$][\w$.]*\s*\}", "객체 spread/rest {...x} (Chrome 60) → Object.assign"),
    (r"\basync\s+(function|\(|[A-Za-z_$][\w$]*\s*=>)|\bawait\s", "async/await (Chrome 55) → Promise.then"),
    (r"\bcatch\s*\{", "catch {} (Chrome 66) → catch (e) {}"),
    (r"\.replaceAll\(", "replaceAll (Chrome 85)"),
    (r"\.flat(Map)?\(", "flat/flatMap (Chrome 69)"),
    (r"Object\.fromEntries", "Object.fromEntries (Chrome 73)"),
    (r"\.at\(-?\d", ".at() (Chrome 92)"),
    (r"\bstructuredClone\b|\bglobalThis\b", "structuredClone/globalThis"),
    (r"\.finally\(", "Promise.finally (Chrome 63)"),
    (r"\.matchAll\(", "matchAll (Chrome 73)"),
    (r"\.padEnd\(", "padEnd (Chrome 57, 폴리필 없음)"),
    (r"\.toggleAttribute\(", "toggleAttribute (Chrome 69)"),
    (r"\.(append|prepend|replaceWith|before|after)\((?!\s*\))", "ChildNode.append/prepend… (Chrome 54) → appendChild/insertBefore"),
    (r"\bnew\s+(ResizeObserver|IntersectionObserver|AbortController)\b", "ResizeObserver/IntersectionObserver/AbortController (51~66)"),
    (r"^\s*(import|export)\s", "ES 모듈 (Chrome 61)"),
]


def strip_js(src: str) -> tuple[str, str]:
    """(코드만, 문자열만). 주석은 버리고, 문자열 내용은 따로 모은다. 템플릿의 ${...} 는 코드로 본다."""
    code, strs = [], []
    i, n = 0, len(src)
    stack: list[str] = []  # 템플릿 중첩: '`' 또는 '{'
    while i < n:
        ch = src[i]
        top = stack[-1] if stack else None
        if top == "`":
            if ch == "\\":
                strs.append(src[i:i + 2]); i += 2; continue
            if ch == "`":
                stack.pop(); code.append("``"); i += 1; continue
            if src.startswith("${", i):
                stack.append("{"); code.append("${"); i += 2; continue
            strs.append(ch); code.append(" " if ch != "\n" else "\n"); i += 1; continue
        if src.startswith("//", i):
            j = src.find("\n", i); j = n if j == -1 else j
            i = j; continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2); j = n if j == -1 else j + 2
            code.append("\n" * src.count("\n", i, j)); i = j; continue
        if ch in "'\"":
            j = i + 1
            while j < n and src[j] != ch and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            strs.append(src[i + 1:j]); code.append(ch + ch); i = j + 1; continue
        if ch == "`":
            stack.append("`"); code.append("`"); i += 1; continue
        if top == "{":
            if ch == "{":
                stack.append("{")
            elif ch == "}":
                stack.pop()
                if stack and stack[-1] == "`":
                    code.append("}"); i += 1; continue
        code.append(ch); i += 1
    return "".join(code), "\n".join(strs)


def files(dirs: list[Path]) -> list[Path]:
    out = []
    for d in dirs:
        for p in sorted(d.rglob("*")):
            if p.suffix in (".css", ".js", ".html") and p.name not in SKIP_FILES:
                out.append(p)
    return out


def scan(path: Path) -> list[tuple[int, str]]:
    text = path.read_text(encoding="utf-8")
    hits: list[tuple[int, str]] = []

    def run(rules, body, src_for_lines):
        for pat, why in rules:
            for m in re.finditer(pat, body, flags=re.M):
                line = src_for_lines.count("\n", 0, m.start()) + 1
                hits.append((line, why))

    if path.suffix == ".css":
        body = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
        run(CSS_RULES, body, body)
    elif path.suffix == ".js":
        code, _ = strip_js(text)
        run(JS_RULES, code, code)
        # 인라인 스타일(템플릿 문자열 안의 style="…")은 CSS 규칙으로
        for m in re.finditer(r"style=\"([^\"]*)\"|style='([^']*)'", text):
            frag = m.group(1) or m.group(2) or ""
            for pat, why in CSS_RULES:
                if re.search(pat, frag):
                    hits.append((text.count("\n", 0, m.start()) + 1, "인라인 " + why))
    elif path.suffix == ".html":
        for m in re.finditer(r"<style>(.*?)</style>|style=\"([^\"]*)\"", text, flags=re.S):
            frag = m.group(1) or m.group(2) or ""
            for pat, why in CSS_RULES:
                if re.search(pat, frag):
                    hits.append((text.count("\n", 0, m.start()) + 1, "인라인 " + why))
    return sorted(set(hits))


def main() -> int:
    errors = 0
    for group, strict in ((STRICT, True), (LENIENT, False)):
        for p in files(group):
            for line, why in scan(p):
                tag = "ERROR" if strict else "warn "
                errors += strict
                print(f"{tag} {p.relative_to(ROOT)}:{line}  {why}")
    # 페이지가 compat.js 를 스타일보다 먼저 싣는지
    for page in (WEB / "temi" / "index.html", WEB / "parent" / "index.html"):
        if page.exists():
            t = page.read_text(encoding="utf-8")
            i, j = t.find("shared/compat.js"), t.find('href="styles.css"')
            if i == -1 or j == -1 or i > j:
                print(f"ERROR {page.relative_to(ROOT)}  compat.js(data-nogap) 를 styles.css 링크 바로 앞에 넣을 것")
                errors += 1
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_flexgap_fallback.py"), "--check"], capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout.strip())
        errors += 1
    print(f"\n{'통과' if not errors else f'오류 {errors}개'} (하한 Chrome 51 기준 정적 검사)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
