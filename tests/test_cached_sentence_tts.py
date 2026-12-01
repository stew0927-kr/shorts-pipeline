"""문장 단위 캐시 TTS 테스트 — 부분 재생성·타임코드·오프라인 결정성.

    python -m pytest tests/test_cached_sentence_tts.py -q

네트워크를 쓰지 않는다(``silent`` / 테스트 스텁 엔진만 사용). 캐시 키 규칙과
"바뀐 문장만 합성" 이 이 파일이 지키는 계약이다.
"""

from __future__ import annotations

import hashlib
import json
import sys
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models import SceneText  # noqa: E402
from src.profile import TTSConfig  # noqa: E402
from src.providers.tts import PROVIDERS, create_tts, provider_names  # noqa: E402
from src.providers.tts.base import TTSError  # noqa: E402
from src.providers.tts.cached_sentence_tts import (  # noqa: E402
    CachedSentenceTTSProvider,
    rate_to_speed,
    sentence_cache_key,
    speed_to_rate,
    split_sentences,
)
from src.providers.tts.silent_provider import SilentTTSProvider  # noqa: E402


class CountingTTS(SilentTTSProvider):
    """합성 호출을 세는 스텁(무엇이 실제로 다시 합성됐는지 확인용)."""

    name = "counting"

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def synthesize(self, text, lang, out_path, **kwargs):  # type: ignore[override]
        self.calls.append(text)
        return super().synthesize(text, lang, out_path, **kwargs)


def _config(**kwargs) -> TTSConfig:
    return TTSConfig(provider="cached_sentence", options={"inner": "silent"}, **kwargs)


def _provider(tmp_path: Path, inner=None, **kwargs) -> CachedSentenceTTSProvider:
    return CachedSentenceTTSProvider(
        _config(),
        inner=inner if inner is not None else "silent",
        cache_dir=tmp_path / "cache",
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 순수 규칙
# ---------------------------------------------------------------------------
def test_split_sentences_keeps_numbers_and_lines() -> None:
    text = "밤이 올림포스를 덮었다. 제우스는 예언을 떠올린다! 정말? 3.5초 뒤...\n둘째 줄"
    assert split_sentences(text) == [
        "밤이 올림포스를 덮었다.",
        "제우스는 예언을 떠올린다!",
        "정말?",
        "3.5초 뒤...",
        "둘째 줄",
    ]
    assert split_sentences("   ") == []


def test_cache_key_is_sha256_of_text_voice_speed() -> None:
    expected = hashlib.sha256("안녕\u001fko-KR-A\u001f1.150".encode("utf-8")).hexdigest()
    assert sentence_cache_key("안녕", "ko-KR-A", 1.15) == expected
    # 문장/음성/배속 중 하나만 바뀌어도 다른 키
    assert len({sentence_cache_key("안녕", "ko-KR-A", 1.15), sentence_cache_key("안녕!", "ko-KR-A", 1.15),
                sentence_cache_key("안녕", "ko-KR-B", 1.15), sentence_cache_key("안녕", "ko-KR-A", 1.0)}) == 4


def test_speed_and_rate_roundtrip() -> None:
    assert speed_to_rate(1.15) == "+15%"
    assert speed_to_rate(0.96) == "-4%"
    assert speed_to_rate(None) == "+0%"
    assert rate_to_speed("+15%") == pytest.approx(1.15)
    assert rate_to_speed("-4%") == pytest.approx(0.96)
    assert rate_to_speed("빠르게") == 1.0


def test_provider_is_registered_and_wraps_an_engine() -> None:
    assert "cached_sentence" in provider_names()
    assert PROVIDERS["cached_sentence"] is CachedSentenceTTSProvider
    provider = create_tts("cached_sentence", _config())
    assert provider.name == "cached_sentence"
    assert provider.inner_name == "silent"
    ok, reason = provider.available()
    assert ok and "silent" in reason


def test_inner_cannot_be_itself() -> None:
    provider = CachedSentenceTTSProvider(_config(), inner="cached_sentence")
    ok, reason = provider.available()
    assert ok is False and "자기 자신" in reason
    with pytest.raises(TTSError):
        provider.synthesize("문장.", "ko", Path("/tmp/should-not-exist.wav"))


def test_invalid_speed_is_rejected(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    with pytest.raises(TTSError):
        provider.synthesize_sentences(["문장"], "ko", tmp_path / "out", speed=3.0)


# ---------------------------------------------------------------------------
# 캐시 & 부분 재생성
# ---------------------------------------------------------------------------
def test_first_run_synthesizes_then_cache_hits(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    out = tmp_path / "out"
    first = provider.synthesize_sentences(["첫 문장.", "둘째 문장."], "ko", out)
    assert [item.cached for item in first] == [False, False]
    assert all(item.audio_path and Path(item.audio_path).is_file() for item in first)
    assert Path(first[0].audio_path).suffix == ".wav"  # 감싼 엔진(silent)의 형식을 따른다

    second = provider.synthesize_sentences(["첫 문장.", "둘째 문장."], "ko", out)
    assert [item.cached for item in second] == [True, True]
    assert [item.duration_s for item in first] == [item.duration_s for item in second]

    index = json.loads((tmp_path / "cache" / "index.json").read_text(encoding="utf-8"))
    assert index["version"] == 1
    assert len(index["entries"]) == 2
    assert all(entry["duration_s"] > 0 for entry in index["entries"].values())


def test_only_changed_sentence_is_resynthesized(tmp_path: Path) -> None:
    inner = CountingTTS()
    provider = _provider(tmp_path, inner=inner)
    out = tmp_path / "out"

    provider.synthesize_sentences(["가. 나. 다."][0:1], "ko", out)  # 첫 실행 준비
    provider.synthesize_sentences(["첫 문장.", "가운데 문장.", "마지막 문장."], "ko", out)
    assert inner.calls == ["가. 나. 다.", "첫 문장.", "가운데 문장.", "마지막 문장."]

    inner.calls.clear()
    timings = provider.synthesize_sentences(["첫 문장.", "바뀐 가운데 문장.", "마지막 문장."], "ko", out)
    assert inner.calls == ["바뀐 가운데 문장."]  # 바뀐 문장 하나만 다시 합성
    assert [item.cached for item in timings] == [True, False, True]


def test_force_rebuilds_every_sentence(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    out = tmp_path / "out"
    provider.synthesize_sentences(["문장 하나."], "ko", out)
    forced = provider.synthesize_sentences(["문장 하나."], "ko", out, force=True)
    assert forced[0].cached is False


def test_speed_and_voice_are_part_of_the_cache(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    out = tmp_path / "out"
    base = provider.synthesize_sentences(["같은 문장."], "ko", out, voice="v1", speed=1.0)
    slower = provider.synthesize_sentences(["같은 문장."], "ko", out, voice="v1", speed=0.9)
    other_voice = provider.synthesize_sentences(["같은 문장."], "ko", out, voice="v2", speed=1.0)
    assert base[0].cached is False
    assert slower[0].cached is False
    assert other_voice[0].cached is False


def test_cache_survives_a_new_provider_instance(tmp_path: Path) -> None:
    out = tmp_path / "out"
    _provider(tmp_path).synthesize_sentences(["이어지는 문장."], "ko", out)
    again = _provider(tmp_path).synthesize_sentences(["이어지는 문장."], "ko", out)
    assert again[0].cached is True


# ---------------------------------------------------------------------------
# 타임코드
# ---------------------------------------------------------------------------
def test_timecodes_are_contiguous_and_offset_by_scene(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    scenes = [
        SceneText("scene_01", "첫 문장. 둘째 문장.", hint_duration_s=5),
        SceneText("scene_02", "셋째 문장.", index=2),
    ]
    result = provider.synthesize_timeline(scenes, "ko", tmp_path / "out", profile="myth_papercraft")

    sentences = result.sentences
    assert [item.index for item in sentences] == [1, 2, 3]
    assert sentences[0].start_s == 0.0
    assert sentences[1].start_s == pytest.approx(sentences[0].end_s)
    # 첫 장면의 힌트(5초)가 다음 장면 시작을 밀어 준다
    assert result.scenes[1].start_s == pytest.approx(5.0)
    assert sentences[2].start_s == pytest.approx(5.0)
    assert result.total_duration_s == pytest.approx(result.scenes[1].end_s)
    assert result.scenes[0].effective_duration_s == pytest.approx(5.0)
    assert result.lang == "ko" and result.provider == "cached_sentence"
    assert result.to_dict()["sentence_count"] == 3


def test_injected_sentences_override_automatic_split(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    scene = SceneText("scene_01", "원문은 한 덩어리입니다.", sentences=("가. 나.", "다."))
    result = provider.synthesize_timeline([scene], "ko", tmp_path / "out")
    assert [item.text for item in result.sentences] == ["가. 나.", "다."]


def test_empty_scene_is_reported_as_warning(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    result = provider.synthesize_timeline([SceneText("scene_01", "   ")], "ko", tmp_path / "out")
    assert result.sentences == []
    assert result.warnings and "scene_01" in result.warnings[0]


# ---------------------------------------------------------------------------
# 파이프라인 단일 합성 경로 (TTSProvider.synthesize)
# ---------------------------------------------------------------------------
def test_synthesize_returns_track_and_reuses_cache(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    target = tmp_path / "narration" / "00_scene.wav"
    first = provider.synthesize("한 장면 전체 문단입니다.", "ko", target)
    assert first.audio_path and Path(first.audio_path) == target
    assert first.duration_s > 0
    assert first.meta["cached"] is False
    assert first.provider == "cached_sentence"

    second = provider.synthesize("한 장면 전체 문단입니다.", "ko", target)
    assert second.duration_s == first.duration_s
    assert second.meta["cached"] is True


def test_synthesize_honours_rate(tmp_path: Path) -> None:
    inner = CountingTTS()
    provider = _provider(tmp_path, inner=inner, speed=1.0)
    provider.synthesize("문장.", "ko", tmp_path / "a.wav")
    provider.synthesize("문장.", "ko", tmp_path / "b.wav", rate="+15%")
    assert len(inner.calls) == 2  # rate 가 다르면 다른 캐시 키
    with wave.open(str(tmp_path / "b.wav"), "rb") as handle:  # 스텁도 실제 WAV 를 만든다
        assert handle.getnframes() > 0


# ---------------------------------------------------------------------------
# head/tail 패딩 — 타임라인이 실제 렌더 길이와 같아지는 규칙 (P0-5)
# ---------------------------------------------------------------------------
def test_padding_matches_the_render_formula(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    scenes = [
        SceneText("scene_01", "첫 문장. 둘째 문장."),
        SceneText("scene_02", "셋째 문장.", index=2),
    ]
    result = provider.synthesize_timeline(
        scenes,
        "ko",
        tmp_path / "out",
        head_padding_s=0.3,
        tail_padding_s=0.65,
    )
    first, second = result.scenes
    narration = round(sum(item.duration_s for item in first.sentences), 3)
    assert result.head_padding_s == pytest.approx(0.3)
    assert result.tail_padding_s == pytest.approx(0.65)
    assert first.duration_s == pytest.approx(narration)
    assert first.head_padding_s == pytest.approx(0.3) and first.tail_padding_s == pytest.approx(0.65)
    # 장면 길이 = head + 발화 + tail  (pipeline.build_language 와 같은 식)
    assert first.render_duration_s == pytest.approx(round(narration + 0.3 + 0.65, 3))
    assert first.end_s == pytest.approx(first.render_duration_s)
    # 첫 발화는 장면 시작 + head 에서 시작한다
    assert result.sentences[0].start_s == pytest.approx(0.3)
    # 다음 장면은 앞 장면의 렌더 길이만큼 밀리고, 그 첫 발화도 + head
    assert second.start_s == pytest.approx(first.render_duration_s)
    assert second.sentences[0].start_s == pytest.approx(round(first.render_duration_s + 0.3, 3))
    assert result.total_duration_s == pytest.approx(round(first.render_duration_s + second.render_duration_s, 3))
    assert result.to_dict()["scenes"][0]["render_duration_s"] == pytest.approx(first.render_duration_s)


def test_hint_still_wins_over_padding(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    scenes = [
        SceneText("scene_01", "짧은 문장.", hint_duration_s=5.0),
        SceneText("scene_02", "다음 문장.", index=2),
    ]
    result = provider.synthesize_timeline(
        scenes, "ko", tmp_path / "out", head_padding_s=0.3, tail_padding_s=0.65
    )
    assert result.scenes[0].render_duration_s == pytest.approx(5.0)
    assert result.scenes[1].start_s == pytest.approx(5.0)


def test_zero_padding_keeps_the_old_timeline(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    scene = SceneText("scene_01", "한 장면뿐.")
    result = provider.synthesize_timeline([scene], "ko", tmp_path / "out")
    assert result.head_padding_s == 0.0 and result.tail_padding_s == 0.0
    assert result.sentences[0].start_s == 0.0
    assert result.scenes[0].render_duration_s == pytest.approx(result.scenes[0].duration_s)


# ---------------------------------------------------------------------------
# 단어 타임스탬프 유지 (P1-1)
# ---------------------------------------------------------------------------
def test_sentence_timings_keep_words(tmp_path: Path) -> None:
    """캐시 경로에서도 ``SentenceTiming.words`` 가 채워져 자막이 글자 수 비례로 떨어지지 않는다."""
    provider = _provider(tmp_path)
    first, second = provider.synthesize_sentences(
        ["첫 문장입니다.", "둘째 문장입니다."], "ko", tmp_path / "out"
    )
    assert first.words and len(first.words) >= 2
    assert [word.word for word in first.words][0] == "첫"
    assert first.words[0].start_s >= 0.0
    assert first.words[-1].end_s <= first.duration_s + 0.001
    assert all(
        first.words[index].start_s <= first.words[index + 1].start_s
        for index in range(len(first.words) - 1)
    )
    # 둘째 문장의 단어는 첫 문장 길이만큼 뒤로 밀려 있다(전체 타임라인 기준).
    assert second.words[0].start_s == pytest.approx(first.duration_s + 0.08, abs=0.02)
    assert second.words[-1].end_s <= second.end_s + 0.001
    # 응답에도 단어 타임이 실린다(스튜디오 ③ 타임코드표가 쓸 수 있게).
    payload = first.to_dict()
    assert payload["words"][0]["word"] == "첫"


def test_words_survive_a_cache_hit(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    out = tmp_path / "out"
    first = provider.synthesize_sentences(["문장 하나입니다."], "ko", out)
    again = _provider(tmp_path).synthesize_sentences(["문장 하나입니다."], "ko", out)

    assert again[0].cached is True
    assert [word.word for word in again[0].words] == [word.word for word in first[0].words]
    assert [word.start_s for word in again[0].words] == [word.start_s for word in first[0].words]

    index = json.loads((tmp_path / "cache" / "index.json").read_text(encoding="utf-8"))
    entry = next(iter(index["entries"].values()))
    assert entry["words"] and entry["words"][0]["word"] == "문장"


def test_paragraph_synthesis_returns_words(tmp_path: Path) -> None:
    """파이프라인의 장면 단위 합성(synthesize)도 단어 타임을 돌려준다(자막 큐가 이걸 쓴다)."""
    provider = _provider(tmp_path)
    track = provider.synthesize("한 문단 예시입니다.", "ko", tmp_path / "a.wav")
    assert track.words and track.words[0].word == "한"
    assert track.words[-1].end_s <= track.duration_s + 0.001


# ---------------------------------------------------------------------------
# 재시도·캐시 상한 (P1-4)
# ---------------------------------------------------------------------------
class FlakyTTS(SilentTTSProvider):
    """처음 N번 실패하고 그 뒤 성공하는 스텁(레이트리밋 흉내)."""

    name = "flaky"

    def __init__(self, failures: int = 2) -> None:
        super().__init__()
        self.failures = failures
        self.calls = 0

    def synthesize(self, text, lang, out_path, **kwargs):  # type: ignore[override]
        self.calls += 1
        if self.calls <= self.failures:
            raise TTSError(f"일시 오류 {self.calls}")
        return super().synthesize(text, lang, out_path, **kwargs)


def test_transient_tts_errors_are_retried(tmp_path: Path) -> None:
    inner = FlakyTTS(failures=2)
    provider = _provider(tmp_path, inner=inner, retries=2, retry_delay_s=0)
    timings = provider.synthesize_sentences(["재시도 문장입니다."], "ko", tmp_path / "out")
    assert inner.calls == 3  # 2번 실패 + 1번 성공
    assert timings[0].duration_s > 0
    assert Path(timings[0].audio_path).is_file()


def test_tts_retry_gives_up_after_the_configured_attempts(tmp_path: Path) -> None:
    inner = FlakyTTS(failures=99)
    provider = _provider(tmp_path, inner=inner, retries=2, retry_delay_s=0)
    with pytest.raises(TTSError):
        provider.synthesize_sentences(["끝내 실패하는 문장."], "ko", tmp_path / "out")
    assert inner.calls == 3


def test_cache_is_pruned_to_the_entry_limit(tmp_path: Path) -> None:
    provider = _provider(tmp_path, max_entries=2)
    assert provider.cache_stats()["max_entries"] == 2
    provider.synthesize_sentences(["첫 문장.", "둘째 문장.", "셋째 문장."], "ko", tmp_path / "out")

    index = json.loads((tmp_path / "cache" / "index.json").read_text(encoding="utf-8"))
    assert len(index["entries"]) == 2
    texts = {entry["text"] for entry in index["entries"].values()}
    assert "첫 문장." not in texts  # 가장 오래된 문장부터 지운다
    assert texts == {"둘째 문장.", "셋째 문장."}
    assert len(list((tmp_path / "cache").glob("*.wav"))) == 2

    stats = provider.cache_stats()
    assert stats["sentences"] == 2 and stats["bytes"] > 0

    # 명시적으로 더 줄일 수도 있다(운영/디스크 관리).
    pruned = provider.prune(limit=1)
    assert pruned["removed"] == 1 and pruned["sentences"] == 1
