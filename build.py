"""Puts state/data.json into ui/index.html in place of /*DATA*/ and writes state/index.html.

  python build.py [--data DIR] [--state DIR] [--api /api]

Without --api the page is static: it shows everything, but buttons save nothing (good for a screenshot or a share).
server.py builds with --api /api so the buttons save.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I leaves the script folder off sys.path
from common import HERE, dirs, rest, utf8_stdout  # noqa: E402

UI = HERE / "ui" / "index.html"
KEYS = ("AG", "P", "GROUPS", "CAL", "CFG", "META")


def js(obj):
    # Every "<" as <: no "</script>" can close the tag and no "<!--" can switch the parser into
    # its escaped-script state and swallow the rest of the page. U+2028/2029 break older JS parsers.
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def render(data, api=None, template=UI):
    tpl = Path(template).read_text(encoding="utf-8")
    if tpl.count("/*DATA*/") != 1:
        raise SystemExit("template must contain /*DATA*/ exactly once")
    missing = [k for k in KEYS if k not in data]
    if missing:
        raise SystemExit("data.json is missing " + ", ".join(missing) + " - run collect.py")
    block = "".join(f"const {k}={js(data[k])};\n" for k in KEYS)
    if api:
        block = f"window.OPS_API={js(api)};\n" + block
    return tpl.replace("/*DATA*/", block, 1)


def build(state_dir, api=None):
    data = json.loads((Path(state_dir) / "data.json").read_text(encoding="utf-8"))
    out = Path(state_dir) / "index.html"
    out.write_text(render(data, api), encoding="utf-8")
    return out


def main(argv):
    _, state_dir = dirs(argv)
    a = rest(argv)
    print(build(state_dir, a[a.index("--api") + 1] if "--api" in a else None))


if __name__ == "__main__":
    utf8_stdout()
    main(sys.argv[1:])
