"""자막 큐 계산과 자막 폭 측정(순수 함수만).

이 모듈은 파이프라인의 "텍스트 -> 시간" 변환을 한곳에 모은다. 파일 하나만 있으면
자막 규칙을 검증할 수 있고, 합성기(``src.composer``)와 빌드 순서(``src.pipeline``)는
같은 폭 계산을 공유한다(자막이 두 줄을 넘어 잘리는 일을 막는 규칙이 한 벌이 되도록).

    text + duration_s ─split_cues─> [SubtitleCue]   (빌드: 장면별 나레이션 길이 기준)
    [SubtitleCue] ─wrap_cue_text/ass_time─> .ass     (합성: libass 스타일)

규칙
    * 문장 -> 줄(``max_chars_per_line`` 폭) -> 큐(``max_lines`` 줄) 순으로 묶는다.
    * TTS 가 단어 타임스탬프를 주면 그 시간에 맞추고, 없으면 글자 수 비례로 나눈다.
    * 폭은 ``display_width`` 로 센다(한글/한자/가나는 1칸, 라틴 문자는 0.55칸).

의존성: ``src.models`` 만 쓴다(ffmpeg/Pillow 없이 테스트 가능).
"""

from __future__ import annotations

import re
from typing import Sequence

from .models import SubtitleCue, WordTiming

#: 자막 한 큐의 최소 표시 시간(초). 너무 짧으면 깜빡임으로 보인다.
MIN_CUE_S = 0.7

#: 문장부호 뒤에 공백이나 끝이 올 때만 문장을 끊는다(소수점·약어 오분할 방지).
SENTENCE_END = re.compile(r"[.!?。！？…]['\"”’)\]]*$")


# ---------------------------------------------------------------------------
# 폭 측정
# ---------------------------------------------------------------------------
def display_width(text: str) -> float:
    """한글/한자/가나는 1.0, 라틴 문자는 0.55 칸으로 세는 어림 폭."""
    width = 0.0
    for char in text:
        code = ord(char)
        if code < 0x2E80:
            width += 0.55
        else:
            width += 1.0
    return width


def wrap_cue_text(text: str, max_chars_per_line: int, max_lines: int) -> list[str]:
    """자막 한 덩어리를 줄바꿈한다. ``\\N`` 두 줄을 넘으면 마지막 줄을 말줄임으로 자른다."""
    text = " ".join((text or "").split())
    if not text:
        return [""]
    max_width = float(max_chars_per_line)
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = f"{current} {word}".strip()
        if display_width(candidate) <= max_width or not current:
            if display_width(word) > max_width and not current:
                chunk = ""
                for char in word:
                    if display_width(chunk + char) > max_width and chunk:
                        lines.append(chunk)
                        chunk = char
                    else:
                        chunk += char
                current = chunk
            else:
                current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        kept = lines[:max_lines]
        kept[-1] = kept[-1].rstrip(" ,.;:") + " …"
        return kept
    return lines


def ass_time(seconds: float) -> str:
    """초 -> ASS 타임코드 ``H:MM:SS.cc``."""
    seconds = max(0.0, float(seconds))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    whole = int(secs)
    centis = int(round((secs - whole) * 100))
    if centis >= 100:
        centis = 99
    return f"{hours}:{minutes:02d}:{whole:02d}.{centis:02d}"


# ---------------------------------------------------------------------------
# 자막 세로 위치(subtitle_y 0~1 -> 실제 좌표)
# ---------------------------------------------------------------------------
def _clamp_unit(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def subtitle_center_y(subtitle_y: float, video_height: int) -> int:
    """``subtitle_y``(0=맨 위, 1=맨 아래) -> 자막 블록 **가운데**의 y 픽셀.

    프리뷰(``ui/studio.js``)가 ``top: subtitle_y; transform: translateY(-50%)`` 로 놓는 것과
    같은 기준이다. 합성기는 이 값을 ``\\pos`` 의 y 로 써서 프리뷰와 렌더가 같은 자리에 오게 한다.
    """
    height = max(1, int(video_height))
    return int(round(_clamp_unit(subtitle_y) * height))


def subtitle_margin_v(
    subtitle_y: float,
    video_height: int,
    *,
    font_size: int = 58,
    max_lines: int = 2,
    line_spacing: float = 1.2,
    alignment: int = 2,
) -> int:
    """``subtitle_y`` -> ASS ``MarginV``(프레임 가장자리에서 자막 블록까지의 거리).

    ``\\pos`` 오버라이드를 쓸 수 없는 소비자(외부 편집기 등)를 위한 값이다. 정렬이 아래
    기준(1/2/3)이면 아래에서, 위 기준(7/8/9)이면 위에서 잰다. ``\\pos`` 를 쓰는 기본
    경로와 같은 자리에 오도록 블록 높이(줄 수 × 글자 크기 × 행간)의 절반을 보정한다.
    """
    height = max(1, int(video_height))
    block = max(1.0, float(max(1, int(max_lines))) * float(font_size) * float(line_spacing))
    center = _clamp_unit(subtitle_y) * height
    if int(alignment) in (7, 8, 9):  # 위 기준
        return int(max(0, min(height - 1, round(center - block / 2))))
    return int(max(0, min(height - 1, round(height - center - block / 2))))


def ass_position_tags(
    video_width: int,
    video_height: int,
    subtitle_y: float,
    *,
    alignment: int = 5,
) -> str:
    """``\\an5\\pos(cx, cy)`` 오버라이드 태그. 자막 블록 가운데를 그 점에 맞춘다.

    Dialogue 줄 앞에 붙이면 Style 의 MarginV 대신 이 좌표가 쓰인다(alignment 5 = 화면 가운데).
    """
    width = max(1, int(video_width))
    cx = int(round(width / 2))
    cy = subtitle_center_y(subtitle_y, video_height)
    return f"{{\\an{int(alignment)}\\pos({cx},{cy})}}"


# ---------------------------------------------------------------------------
# 큐 나누기
# ---------------------------------------------------------------------------
def split_cues(
    text: str,
    duration_s: float,
    *,
    offset_s: float = 0.0,
    words: Sequence[WordTiming] | None = None,
    max_chars_per_line: int = 16,
    max_lines: int = 2,
) -> list[SubtitleCue]:
    """문장을 자막 큐로 나누고, 단어 타임스탬프가 있으면 그 시간에 맞춘다.

    단어 타임스탬프가 없으면 글자 수 비례로 나눈다(음성 길이는 이미 알고 있으므로 충분히 정확하다).
    """
    text = " ".join((text or "").split())
    if not text or duration_s <= 0:
        return []

    width_limit = max(8, max_chars_per_line * max_lines)
    units = _split_units(text, width_limit, max_chars_per_line)
    spans = _word_spans(text, words) if words else []

    cues: list[SubtitleCue] = []
    for unit_text, char_start, char_end in units:
        start = _time_at(char_start, text, duration_s, spans)
        end = _time_at(char_end, text, duration_s, spans)
        if end - start < MIN_CUE_S:
            end = min(duration_s, start + MIN_CUE_S)
        cues.append(SubtitleCue(round(offset_s + start, 3), round(offset_s + end, 3), unit_text))

    # 겹침/역전 정리 + 마지막 큐가 나레이션 끝을 넘지 않게.
    cleaned: list[SubtitleCue] = []
    for index, cue in enumerate(cues):
        start = max(0.0, cue.start_s - offset_s)
        end = max(start + MIN_CUE_S * 0.6, cue.end_s - offset_s)
        if index + 1 < len(cues):
            next_start = max(0.0, cues[index + 1].start_s - offset_s)
            end = min(end, next_start)
        end = min(end, duration_s)
        if end - start < 0.25:
            end = min(duration_s, start + 0.25)
        cleaned.append(SubtitleCue(round(offset_s + start, 3), round(offset_s + end, 3), cue.text))
    return cleaned


def _split_units(text: str, width_limit: float, per_line: int) -> list[tuple[str, int, int]]:
    """(큐 텍스트, 시작 글자 인덱스, 끝 글자 인덱스) 목록.

    문장 -> 줄(``per_line`` 폭) -> 큐(``max_lines`` 줄) 순으로 묶는다. 합성기의 줄바꿈과
    같은 규칙을 쓰기 때문에, 큐가 두 줄을 넘어 말줄임으로 잘리는 일이 거의 없다.
    마지막 큐가 짧은 한 줄로 떨어지면(예: "2줄 + 떠올린다.") 마지막 두 묶음을 어절 단위로
    다시 나눠 줄 수를 고르게 배분한다(P1-9).
    """
    max_lines = max(1, int(round(width_limit / max(1, per_line))))
    units: list[tuple[str, int, int]] = []
    cursor = 0
    for sentence in _sentences(text):
        start = text.index(sentence, cursor)
        cursor = start + len(sentence)
        lines = _wrap_lines(sentence, per_line)
        groups: list[list[tuple[str, int, int]]] = []
        for line in lines:
            if groups and len(groups[-1]) >= max_lines:
                groups.append([])
            if not groups:
                groups.append([])
            groups[-1].append(line)
        groups = _balance_groups(groups, per_line, width_limit)
        units.extend(_join_group(group, start) for group in groups)
    return [unit for unit in units if unit[0].strip()]


def _balance_groups(
    groups: list[list[tuple[str, int, int]]],
    per_line: int,
    width_limit: float,
) -> list[list[tuple[str, int, int]]]:
    """마지막 묶음이 짧은 한 줄(“고아 줄”)이면 마지막 두 묶음을 어절 단위로 다시 나눈다.

    예) 3줄 문장이 [2줄] + [“떠올린다.”] 로 갈라져 마지막 한 단어만 잠갔다 사라지는 문제.
    두 묶음의 폭을 반으로 나누는 어절 경계를 찾아, 각 묶음이 ``width_limit`` 안에 들게 한다.
    문장 경계는 넘지 않는다(다른 문장과 합치지 않는다).
    """
    if len(groups) < 2:
        return groups
    tail = groups[-1]
    if len(tail) != 1 or display_width(tail[0][0]) >= per_line * 0.8:
        return groups

    combined = " ".join(line[0] for group in groups[-2:] for line in group)
    span_start = groups[-2][0][1]
    span_end = groups[-1][-1][2]
    if len(combined) != span_end - span_start:
        # 공백 없이 긴 토큰을 글자 단위로 쪼갠 경우 위치가 어긋난다 — 시간이 틀어지지 않게 건너뛴다.
        return groups
    if display_width(combined) <= width_limit:
        # 두 줄로 다 들어가면 그냥 하나의 큐로 합친다.
        return groups[:-2] + [[(combined, span_start, span_end)]]

    start = span_start
    words = [
        (match.group(0), start + match.start(), start + match.end())
        for match in re.finditer(r"\S+", combined)
    ]
    best: tuple[float, int] | None = None
    for index in range(1, len(words)):
        first = display_width(" ".join(word for word, _, _ in words[:index]))
        second = display_width(" ".join(word for word, _, _ in words[index:]))
        if first > width_limit or second > width_limit:
            continue
        score = abs(first - second)
        if best is None or score < best[0]:
            best = (score, index)
    if best is None:
        return groups

    index = best[1]
    left = (" ".join(word for word, _, _ in words[:index]), words[0][1], words[index - 1][2])
    right = (" ".join(word for word, _, _ in words[index:]), words[index][1], words[-1][2])
    return groups[:-2] + [[left], [right]]


def _join_group(group: list[tuple[str, int, int]], base: int = 0) -> tuple[str, int, int]:
    offset = base + group[0][1]
    last = group[-1]
    text = " ".join(line for line, _, _ in group)
    return (text, offset, base + last[2])


def _sentences(text: str) -> list[str]:
    """문장부호 뒤에 공백이나 끝이 올 때만 문장을 끊는다(소수점·약어 오분할 방지)."""
    out: list[str] = []
    current = ""
    for index, char in enumerate(text):
        current += char
        if char in ".!?。！？…":
            following = text[index + 1] if index + 1 < len(text) else ""
            if following == "" or following.isspace():
                if SENTENCE_END.search(current.strip()):
                    out.append(current.strip())
                    current = ""
    if current.strip():
        out.append(current.strip())
    return [sentence for sentence in out if sentence]


def _wrap_lines(text: str, per_line: float) -> list[tuple[str, int, int]]:
    """폭 제한에 맞춰 줄을 나눈다: (줄 텍스트, 원문 내 시작, 끝)."""
    lines: list[tuple[str, int, int]] = []
    words: list[tuple[str, int, int]] = []
    for match in re.finditer(r"\S+", text):
        word = match.group(0)
        start = match.start()
        if display_width(word) > per_line:
            # 공백 없는 긴 토큰은 글자 단위로 쪼갠다.
            chunk = ""
            chunk_start = start
            for index, char in enumerate(word):
                if display_width(chunk + char) > per_line and chunk:
                    lines.append((chunk, chunk_start, chunk_start + index))
                    chunk = char
                    chunk_start = start + index
                else:
                    chunk += char
            if chunk:
                lines.append((chunk, chunk_start, start + len(word)))
            continue
        candidate = " ".join([w for w, _, _ in words] + [word])
        if words and display_width(candidate) > per_line:
            lines.append((" ".join(w for w, _, _ in words), words[0][1], words[-1][2]))
            words = [(word, start, start + len(word))]
        else:
            words.append((word, start, start + len(word)))
    if words:
        lines.append((" ".join(w for w, _, _ in words), words[0][1], words[-1][2]))
    return lines


def _word_spans(text: str, words: Sequence[WordTiming]) -> list[tuple[int, int, float, float]]:
    """단어 타임스탬프를 원문 글자 구간에 맞춘다: (시작 글자, 끝 글자, 시작 초, 끝 초)."""
    spans: list[tuple[int, int, float, float]] = []
    cursor = 0
    for word in words:
        token = (word.word or "").strip()
        if not token:
            continue
        index = text.find(token, cursor)
        if index < 0:
            index = text.find(token)
        if index < 0:
            continue
        end = index + len(token)
        spans.append((index, end, float(word.start_s), float(word.end_s)))
        cursor = end
    return spans


def _time_at(char_index: int, text: str, duration_s: float, spans: Sequence[tuple[int, int, float, float]]) -> float:
    """원문 글자 위치 -> 초. 단어 내부는 선형 보간, 단어 밖은 가장 가까운 단어 경계."""
    if not spans:
        cleaned = sum(1 for c in text if not c.isspace()) or 1
        before = sum(1 for c in text[:char_index] if not c.isspace())
        return duration_s * before / cleaned
    if char_index <= spans[0][0]:
        return max(0.0, spans[0][2])
    if char_index >= spans[-1][1]:
        return min(duration_s, spans[-1][3])
    for start, end, t_start, t_end in spans:
        if start <= char_index <= end:
            span = max(1, end - start)
            ratio = (char_index - start) / span
            return t_start + (t_end - t_start) * ratio
    previous = spans[0]
    for span in spans:
        if span[1] <= char_index:
            previous = span
        else:
            break
    return previous[3]


__all__ = [
    "MIN_CUE_S",
    "SENTENCE_END",
    "ass_position_tags",
    "ass_time",
    "display_width",
    "split_cues",
    "subtitle_center_y",
    "subtitle_margin_v",
    "wrap_cue_text",
]
