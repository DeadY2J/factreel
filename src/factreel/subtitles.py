"""Word-by-word "karaoke" subtitles (.ass): short groups of words, the spoken word highlighted, a small pop-in."""
from __future__ import annotations

import re
from pathlib import Path

from .config import Channel

Word = tuple[float, float, str]


def ass_color(hex_color: str) -> str:
    """'#FF3C9A' -> '&H9A3CFF&' (ASS uses BBGGRR)."""
    c = hex_color.lstrip("#").upper()
    if len(c) != 6:
        raise ValueError(f"colour must be #RRGGBB, got {hex_color}")
    return f"&H{c[4:6]}{c[2:4]}{c[0:2]}&"


def ass_time(seconds: float) -> str:
    cs = int(round(max(seconds, 0) * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def attach_punctuation(text: str, words: list[Word]) -> list[Word]:
    """Some engines return words without punctuation; take it back from the original text."""
    result, cursor = [], 0
    for start, end, word in words:
        pos = text.find(word, cursor)
        if pos == -1:
            result.append((start, end, word))
            continue
        stop = pos + len(word)
        while stop < len(text) and not text[stop].isspace() and not text[stop].isalnum():
            stop += 1
        result.append((start, end, text[cursor:stop].strip()))
        cursor = stop
    return result


def group_words(words: list[Word], max_words: int = 3, max_chars: int = 18) -> list[list[Word]]:
    """Short blocks that break at punctuation and pauses."""
    groups, current = [], []
    for i, w in enumerate(words):
        current.append(w)
        chars = sum(len(x[2]) + 1 for x in current)
        ends_phrase = w[2].rstrip("'\"‘’“”»")[-1:] in tuple(".,:;!?")
        pause = i + 1 < len(words) and words[i + 1][0] - w[1] > 0.35
        if len(current) >= max_words or chars >= max_chars or ends_phrase or pause:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def scene_start_times(scenes: list[dict], words: list[Word]) -> list[float]:
    """Second at which the voice starts each scene."""
    text = " ".join(s["text"] for s in scenes)
    positions, cursor = [], 0
    for _, _, word in words:
        pos = text.find(word, cursor)
        positions.append(pos if pos != -1 else cursor)
        if pos != -1:
            cursor = pos + len(word)
    starts, offset = [0.0], 0
    for scene in scenes[:-1]:
        offset += len(scene["text"]) + 1
        idx = next((i for i, p in enumerate(positions) if p >= offset), None)
        starts.append(words[idx][0] if idx is not None else starts[-1])
    return starts


def _clean(word: str, upper: bool) -> str:
    word = word.upper() if upper else word
    word = word.replace("{", "(").replace("}", ")")
    # drop quotes, keep apostrophes between letters/digits (GTA 6'S, it's)
    return re.sub(r"[\"“”«»]", "", re.sub(r"(?<![\w])['‘’]|['‘’](?![\w])", "", word))


# Visible typos that can be detected without any API (idea from a real channel's post-render review)
LINT_RULES = [
    (re.compile(r"\b\d+S\b"), "number glued to an S (lost apostrophe, e.g. 6S instead of 6'S)"),
    (re.compile(r"\b(JAN|FEB|MAR|APR|JUN|JUL|AUG|SEPT?|OCT|NOV|DEC|ENE|ABR|AGO|DIC)\b\.?(?=\s+\d)", re.I),
     "abbreviated month (sounds wrong when read aloud)"),
    (re.compile(r"[{}\\|<>_~^]"), "stray symbol"),
    (re.compile(r"(?<![\w'])(\w+)\s+\1\b", re.I), "repeated word"),
    (re.compile(r"\uFFFD|\?{2,}"), "broken character (encoding problem)"),
]


def lint(lines: list[str]) -> list[str]:
    """Typos visible in the on-screen subtitle lines. Returns human-readable warnings (empty = fine)."""
    issues, seen = [], set()
    for text in lines:
        for rx, why in LINT_RULES:
            if rx.search(text) and (why, text) not in seen:
                seen.add((why, text))
                issues.append(f"{why}: '{text}'")
    return issues


def write_ass(channel: Channel, text: str, words: list[Word], path: Path) -> list[str]:
    """Write the .ass file and return the lint warnings for the lines shown on screen."""
    s = channel["subtitles"]
    w, h = int(channel["video"]["width"]), int(channel["video"]["height"])
    primary = "&H00" + ass_color(s["color"])[2:-1]  # style colours are &HAABBGGRR
    # BorderStyle 1 = outline + shadow (the default). BorderStyle 3 = a box behind
    # the words: libass fills the box with OutlineColour (BackColour is only the
    # shadow), so the box colour goes in OutlineColour and the shadow is turned off.
    # box_opacity is the box's opacity (0 = fully transparent, 1 = solid black);
    # ASS stores the inverse as the alpha byte (00 = opaque, FF = transparent).
    box = bool(s.get("box", False))
    if box:
        opacity = min(max(float(s.get("box_opacity", 0.6)), 0.0), 1.0)
        outline_col = back = f"&H{round((1 - opacity) * 255):02X}000000"
        border_style, shadow = 3, 0
    else:
        outline_col, back, border_style, shadow = "&H00000000", "&H96000000", 1, 4
    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {w}\nPlayResY: {h}\nWrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        f"Style: Default,{s['font']},{int(s['size'])},{primary},{primary},{outline_col},{back},-1,0,0,0,100,100,2,0,"
        f"{border_style},{int(s['outline'])},{shadow},2,80,80,{int(s['margin_v'])},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    hl, base = ass_color(s["highlight"]), ass_color(s["color"])
    groups = group_words(attach_punctuation(text, words), int(s["max_words"]), int(s["max_chars"]))
    lines = [header]
    shown = [" ".join(_clean(w, s["uppercase"]) for _, _, w in group) for group in groups]
    for g, group in enumerate(groups):
        next_start = groups[g + 1][0][0] if g + 1 < len(groups) else None
        group_end = group[-1][1] + 0.4 if next_start is None else min(group[-1][1] + 0.4, next_start)
        for k, (start, _, _) in enumerate(group):
            end = group[k + 1][0] if k + 1 < len(group) else group_end
            parts = [f"{{\\c{hl}}}{_clean(word, s['uppercase'])}{{\\c{base}}}" if j == k else _clean(word, s["uppercase"])
                     for j, (_, _, word) in enumerate(group)]
            pop = "{\\fscx80\\fscy80\\t(0,90,\\fscx100\\fscy100)}" if k == 0 else ""
            lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(max(end, start + 0.05))},Default,,0,0,0,,{pop}{' '.join(parts)}\n")
    path.write_text("".join(lines), encoding="utf-8")
    return lint(shown)
