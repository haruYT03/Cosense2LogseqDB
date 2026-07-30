#!/usr/bin/env python3
"""
cosense2logseq.py — Cosense (Scrapbox) エクスポートJSONをLogseqファイル版グラフに変換する

使い方:
    python cosense2logseq.py export.json output_dir

output_dir/pages/ にページごとの .md が生成される。
その後、Logseq DB版の「Import file graph」で output_dir を指定して取り込む。

変換方針:
- インデント階層 → アウトラインのブロック階層
- [リンク] / #タグ → すべて [[リンク]] 形式
- Gyazo URL → ![](画像URL) 形式（gyazo.com/ID は /raw を付与）
- [name.icon] アイコン記法 → 除去
- [* 強調] [/ 斜体] [- 打消] → Markdown装飾
- [[太字]] → **太字**
- code:名前 ブロック → フェンスコードブロック
- [URL タイトル] / [タイトル URL] → [タイトル](URL)
"""

import json
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------
# ファイル名サニタイズ（Logseqのファイル版命名規則に合わせる）
# ---------------------------------------------------------------

def sanitize_filename(title: str) -> str:
    # Logseqファイル版の慣例: / は namespace 区切りとして %2F にエンコード
    name = title.replace("/", "%2F")
    # OSで使えない文字を置換
    for ch, rep in {
        "\\": "%5C", ":": "%3A", "*": "%2A", "?": "%3F",
        '"': "%22", "<": "%3C", ">": "%3E", "|": "%7C",
    }.items():
        name = name.replace(ch, rep)
    name = name.strip().rstrip(".")
    if not name:
        name = "untitled"
    return name + ".md"


# ---------------------------------------------------------------
# インライン記法の変換
# ---------------------------------------------------------------

URL_RE = re.compile(r"https?://[^\s\]]+")
GYAZO_RE = re.compile(r"https?://(?:i\.)?gyazo\.com/[A-Za-z0-9/._-]+")
IMAGE_EXT_RE = re.compile(r"\.(?:png|jpe?g|gif|webp|svg)$", re.IGNORECASE)

DATE6_RE = re.compile(r"^(\d{2})(\d{2})(\d{2})$")

# Logseq DB版のページ名で使えない/問題を起こす半角記号 → 全角
FULLWIDTH_MAP = str.maketrans({
    "/": "／", "@": "＠", "#": "＃",
    "\\": "＼", ":": "：", "*": "＊", "?": "？",
    '"': "＂", "<": "＜", ">": "＞", "|": "｜",
    "[": "［", "]": "］",
})


def normalize_title(title: str) -> str:
    """ページ名の正規化: yyMMdd→yyyyMMdd変換 + 使用不可記号の全角化"""
    title = title.strip()
    m = DATE6_RE.match(title)
    if m:
        yy, mm, dd = m.groups()
        if 1 <= int(mm) <= 12 and 1 <= int(dd) <= 31:
            return f"20{yy}{mm}{dd}"
    title = title.translate(FULLWIDTH_MAP)
    # 連続する..はページ名に使えない → 全角化（Node.jsのような単独の.は維持）
    title = re.sub(r"\.{2,}", lambda m: "．" * len(m.group(0)), title)
    # 先頭の!もページ名に使えない → 全角化
    if title.startswith("!"):
        title = "！" + title[1:]
    return title


def gyazo_to_image_url(url: str) -> str:
    """gyazo.com/ID 形式を直接画像URLにする（i.gyazo.comや拡張子付きはそのまま）"""
    if url.startswith("https://i.gyazo.com/") or url.startswith("http://i.gyazo.com/"):
        return url
    if IMAGE_EXT_RE.search(url):
        return url
    return url.rstrip("/") + "/raw"


def is_image_url(url: str) -> bool:
    return bool(IMAGE_EXT_RE.search(url)) or "gyazo.com" in url


def convert_bracket(content: str) -> str:
    """[...] の中身を受け取り、変換後の文字列を返す"""
    stripped = content.strip()

    # アイコン記法 → 原文のまま残す
    if re.fullmatch(r"[^\[\]]+\.icon(\*\d+)?", stripped):
        return f"[{stripped}]"

    # 数式 [$ ... ]
    if stripped.startswith("$ "):
        return f"${stripped[2:].strip()}$"

    # 装飾記法 [* text] [/ text] [- text] [_ text] および複合 [*/ text]
    m = re.match(r"^([*/_-]+)\s+(.+)$", content, re.DOTALL)
    if m:
        marks, text = m.group(1), m.group(2)
        text = convert_inline(text)
        if "*" in marks:
            text = f"**{text}**"
        if "/" in marks:
            text = f"*{text}*"
        if "-" in marks:
            text = f"~~{text}~~"
        return text

    urls = URL_RE.findall(content)

    # URLを含む場合
    if urls:
        url = urls[0]
        rest = content.replace(url, "").strip()
        # 動画URL単独 → {{video}}埋め込み
        if not rest and re.search(
            r"(?:youtube\.com/watch|youtu\.be/|vimeo\.com/\d)", url
        ):
            return f"{{{{video {url}}}}}"
        # Gyazo・画像URL → 画像埋め込み
        if is_image_url(url):
            img = gyazo_to_image_url(url) if "gyazo.com" in url else url
            if rest and URL_RE.fullmatch(rest):
                # [画像URL リンクURL] → リンク付き画像
                return f"[![]({img})]({rest})"
            return f"![]({img})"
        # [URL タイトル] / [タイトル URL] → [タイトル](URL)
        if rest:
            return f"[{rest}]({url})"
        return url

    # 外部プロジェクトリンク [/project/page] → そのままURL化
    if stripped.startswith("/"):
        return f"[{stripped}](https://scrapbox.io{stripped})"

    # それ以外は内部リンク
    return f"[[{normalize_title(stripped)}]]"


def convert_inline(line: str) -> str:
    """1行分のインライン記法を変換する"""
    result = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        # インラインコード `...` は無変換で通す
        if ch == "`":
            end = line.find("`", i + 1)
            if end == -1:
                result.append(line[i:])
                break
            result.append(line[i : end + 1])
            i = end + 1
            continue
        # [[太字]]（Scrapboxの二重括弧は太字）
        if line.startswith("[[", i):
            end = line.find("]]", i + 2)
            if end != -1:
                inner = line[i + 2 : end]
                result.append(f"**{convert_inline(inner)}**")
                i = end + 2
                continue
        # [ ... ]
        if ch == "[":
            end = find_bracket_end(line, i)
            if end != -1:
                inner = line[i + 1 : end]
                result.append(convert_bracket(inner))
                i = end + 1
                continue
        result.append(ch)
        i += 1

    text = "".join(result)

    # #タグ → [[タグ]]（行頭または空白の後の # のみ。#123のような数値のみも対象）
    text = re.sub(
        r"(^|\s)#([^\s\[\]#][^\s\[\]]*)",
        lambda m: f"{m.group(1)}[[{normalize_title(m.group(2))}]]",
        text,
    )
    return text


def find_bracket_end(line: str, start: int) -> int:
    """start位置の [ に対応する ] を探す（ネスト対応）"""
    depth = 0
    for i in range(start, len(line)):
        if line[i] == "[":
            depth += 1
        elif line[i] == "]":
            depth -= 1
            if depth == 0:
                return i
    return -1


# ---------------------------------------------------------------
# ページ変換
# ---------------------------------------------------------------

def indent_level(line: str) -> int:
    """行頭の空白（半角スペース・タブ・全角スペース）の数 = インデント段数"""
    count = 0
    for ch in line:
        if ch in (" ", "\t", "\u3000"):
            count += 1
        else:
            break
    return count


CODE_BLOCK_RE = re.compile(r"^code:(.*)$")
TABLE_BLOCK_RE = re.compile(r"^table:(.*)$")

EXT_TO_LANG = {
    "py": "python", "js": "javascript", "ts": "typescript",
    "rb": "ruby", "sh": "bash", "md": "markdown",
    "json": "json", "html": "html", "css": "css",
    "c": "c", "cpp": "cpp", "java": "java", "rs": "rust", "go": "go",
    "sql": "sql", "yml": "yaml", "yaml": "yaml", "tex": "latex",
}


def guess_lang(name: str) -> str:
    name = name.strip()
    if "." in name:
        ext = name.rsplit(".", 1)[-1].lower()
        return EXT_TO_LANG.get(ext, ext)
    return name.lower()


def convert_page(lines: list[str]) -> str:
    """1ページ分の行リスト（先頭はタイトル）をLogseq Markdownに変換"""
    out = []
    i = 1  # 先頭行はタイトルなのでスキップ
    n = len(lines)
    stack = []  # 祖先行のrawインデント値。正規化後の深さ = len(stack)

    def norm_depth(raw: int) -> int:
        while stack and stack[-1] >= raw:
            stack.pop()
        d = len(stack)
        stack.append(raw)
        return d

    while i < n:
        raw = lines[i]
        depth = indent_level(raw)
        content = raw[depth:]

        # 空行 → 空ブロック
        if content.strip() == "":
            out.append("-")
            i += 1
            continue

        # コードブロック / テーブルブロック
        m = CODE_BLOCK_RE.match(content) or TABLE_BLOCK_RE.match(content)
        if m:
            is_code = content.startswith("code:")
            name = m.group(1)
            block_lines = []
            j = i + 1
            while j < n:
                sub_raw = lines[j]
                if sub_raw.strip() == "":
                    block_lines.append("")
                    j += 1
                    continue
                sub_depth = indent_level(sub_raw)
                if sub_depth <= depth:
                    break
                # ブロック内はインデント1段分を除去してそのまま保持
                block_lines.append(sub_raw[depth + 1 :])
                j += 1
            # 末尾の空行を落とす
            while block_lines and block_lines[-1] == "":
                block_lines.pop()

            indent = "\t" * norm_depth(depth)
            if is_code:
                lang = guess_lang(name)
                body = "\n".join(f"{indent}  {bl}" for bl in block_lines)
                out.append(
                    f"{indent}- {name.strip()}\n"
                    f"{indent}  ```{lang}\n{body}\n{indent}  ```"
                    if name.strip() and "." in name
                    else f"{indent}- ```{lang}\n{body}\n{indent}  ```"
                )
            else:
                # table: はタブ区切り → Markdownテーブル
                rows = [bl.split("\t") for bl in block_lines if bl != ""]
                tbl = []
                if rows:
                    tbl.append("| " + " | ".join(rows[0]) + " |")
                    tbl.append("|" + "---|" * len(rows[0]))
                    for r in rows[1:]:
                        tbl.append("| " + " | ".join(r) + " |")
                body = "\n".join(f"{indent}  {t}" for t in tbl)
                out.append(f"{indent}- {name.strip()}\n{body}")
            i = j
            continue

        # 引用行
        if content.startswith(">"):
            converted = "> " + convert_inline(content[1:].strip())
        else:
            converted = convert_inline(content)

        out.append("\t" * norm_depth(depth) + "- " + converted)
        i += 1

    return "\n".join(out) + "\n"


# ---------------------------------------------------------------
# main
# ---------------------------------------------------------------

def main():
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)

    src = Path(sys.argv[1])
    dst = Path(sys.argv[2])
    pages_dir = dst / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    # Logseqがグラフとして認識するための最低限の構造
    (dst / "journals").mkdir(exist_ok=True)
    (dst / "logseq").mkdir(exist_ok=True)
    config = dst / "logseq" / "config.edn"
    if not config.exists():
        config.write_text(
            '{:meta/version 1\n :preferred-format :markdown\n'
            ' :preferred-workflow :now\n'
            ' :journal/page-title-format "yyyyMMdd"\n'
            ' :journal/file-name-format "yyyyMMdd"}\n',
            encoding="utf-8",
        )

    with src.open(encoding="utf-8") as f:
        data = json.load(f)

    pages = data.get("pages", [])
    print(f"総ページ数: {len(pages)}")

    seen = {}
    converted = 0
    errors = []

    for page in pages:
        title = normalize_title(page.get("title", "untitled"))
        lines = page.get("lines", [])
        # linesが文字列でなくdict（textキー）の場合に対応
        if lines and isinstance(lines[0], dict):
            lines = [ln.get("text", "") for ln in lines]
        try:
            md = convert_page(lines)
            fname = sanitize_filename(title)
            # ファイル名衝突対策
            if fname in seen:
                seen[fname] += 1
                stem, ext = fname.rsplit(".", 1)
                fname = f"{stem}_{seen[fname]}.{ext}"
            else:
                seen[fname] = 0
            (pages_dir / fname).write_text(md, encoding="utf-8")
            converted += 1
        except Exception as e:
            errors.append((title, repr(e)))

    print(f"変換成功: {converted}")
    if errors:
        print(f"変換失敗: {len(errors)}")
        for title, err in errors[:20]:
            print(f"  - {title}: {err}")
        (dst / "conversion_errors.txt").write_text(
            "\n".join(f"{t}\t{e}" for t, e in errors), encoding="utf-8"
        )
        print(f"失敗一覧: {dst / 'conversion_errors.txt'}")


if __name__ == "__main__":
    main()
