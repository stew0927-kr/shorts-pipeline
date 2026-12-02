"""대본 문장 템플릿과 연출 어휘.

이 파일은 코드가 아니라 **편집 가능한 콘텐츠**다. 문장을 고치거나 장르를 추가할 때
플래너 로직(`base.py`, `rule_planner.py`)을 건드리지 않아도 되도록 분리했다.

구조
----
* ``TEMPLATES`` — 장르별 6비트(훅·전개·상승·반전·클라이맥스·여운) 문장, 제목, CTA, 무대 설명.
  각 문장은 ``{"ko": ..., "en": ...}`` 쌍이라 언어끼리 어긋나지 않는다.
* ``CAMERA_MOVES`` — 2.5D 종이 디오라마에서 실제로 쓸 수 있는 카메라 이동 어휘.
* ``DEPTH_LAYER`` — 레이어 이름 -> 정수 레이어(1=가장 앞, 5=하늘).
* ``GLOSSARY`` — 고유명사 한/영 대응표. LLM 없이 영어 대본을 만들 때 주제어를 옮기는 데 쓴다.

문장 규칙
--------
* 훅은 3초 안에 끝난다: 한국어 24자 이내, 영어 14단어 이내.
* 나레이션은 서사체(반말·평서)로 쓰고, 설명조·존댓말·이모지를 넣지 않는다.
* 화면 하단 1/3은 플랫폼 자막 자리이므로 무대 설명에서 항상 비워 둔다고 적는다.
"""

from __future__ import annotations

from typing import Any

SUPPORTED_LANGUAGES = ("ko", "en")

#: 비트 순서. 6컷이 기본이고, 5컷은 '반전'을 덜어낸다.
BEAT_ROLES_6 = ("hook", "setup", "rise", "turn", "climax", "resolve")
BEAT_ROLES_5 = ("hook", "setup", "rise", "climax", "resolve")

#: 레이어 이름 -> 레이어 번호(1 = 카메라에 가장 가까운 앞 레이어, 5 = 가장 먼 하늘).
DEPTH_LAYER: dict[str, int] = {"foreground": 1, "near": 2, "mid": 3, "far": 4, "sky": 5}

#: 팔레트 ``scene_parts`` 그룹 -> 깊이.
DEPTH_BY_PART: dict[str, str] = {
    "sky": "sky",
    "far": "far",
    "mid": "mid",
    "near": "near",
    "props": "foreground",
}

#: 장면 전환. 렌더러가 모르는 이름을 받지 않도록 합성기 기본값만 쓴다.
TRANSITIONS = ("cut", "fade")

#: 조명 프리셋의 한국어/영어 이름(프롬프트 가독성용). 팔레트에 없는 이름은 그대로 표기한다.
LIGHT_LABELS: dict[str, dict[str, str]] = {
    "day": {"ko": "낮", "en": "day"},
    "golden": {"ko": "황금빛", "en": "golden hour"},
    "dusk": {"ko": "해질녘", "en": "dusk"},
    "night": {"ko": "밤", "en": "night"},
    "mist": {"ko": "안개", "en": "mist"},
    "aquatic": {"ko": "수중", "en": "underwater"},
    "dawn": {"ko": "새벽", "en": "dawn"},
}

CAMERA_MOVES: dict[str, dict[str, Any]] = {
    "slow_push_in": {
        "speed": "slow",
        "easing": "ease_in_out",
        "label": {"ko": "천천히 밀고 들어가기", "en": "slow push in"},
        "describe": {
            "ko": "카메라가 아주 천천히 앞으로 밀고 들어간다. 레이어 간격이 좁아지며 종이 두께와 그림자가 드러난다.",
            "en": "The camera pushes in very slowly; layer gaps narrow and the paper thickness and shadows show.",
        },
    },
    "slow_pull_out": {
        "speed": "slow",
        "easing": "ease_out",
        "label": {"ko": "천천히 물러나기", "en": "slow pull out"},
        "describe": {
            "ko": "카메라가 천천히 뒤로 물러난다. 디오라마 전체가 한 장의 종이 그림처럼 정리된다.",
            "en": "The camera pulls back slowly until the whole diorama reads as one printed sheet.",
        },
    },
    "lateral_pan_right": {
        "speed": "medium",
        "easing": "linear",
        "label": {"ko": "오른쪽으로 흐르기", "en": "lateral pan right"},
        "describe": {
            "ko": "카메라가 오른쪽으로 평행 이동한다. 앞 레이어가 뒤 레이어보다 빠르게 지나가 시차가 생긴다.",
            "en": "The camera slides right; near layers pass faster than far ones, creating parallax.",
        },
    },
    "lateral_pan_left": {
        "speed": "medium",
        "easing": "linear",
        "label": {"ko": "왼쪽으로 흐르기", "en": "lateral pan left"},
        "describe": {
            "ko": "카메라가 왼쪽으로 평행 이동한다. 화면 가장자리에서 다음 레이어가 미리 보인다.",
            "en": "The camera slides left; the next layer is already visible at the frame edge.",
        },
    },
    "crane_up": {
        "speed": "medium",
        "easing": "ease_in_out",
        "label": {"ko": "위로 올라가기", "en": "crane up"},
        "describe": {
            "ko": "카메라가 위로 올라간다. 바닥 레이어가 화면 아래로 빠지고 위쪽 하늘이 열린다.",
            "en": "The camera rises; the ground layer drops out of frame and the sky sheet opens up.",
        },
    },
    "tilt_down": {
        "speed": "slow",
        "easing": "ease_in_out",
        "label": {"ko": "아래로 내려보기", "en": "tilt down"},
        "describe": {
            "ko": "카메라가 아래로 기울며 바닥에 놓인 사물로 시선을 내린다.",
            "en": "The camera tilts down, settling the eye on a prop placed on the ground layer.",
        },
    },
    "orbit_parallax": {
        "speed": "slow",
        "easing": "ease_in_out",
        "label": {"ko": "작게 돌기", "en": "small orbit"},
        "describe": {
            "ko": "카메라가 피사체를 축으로 아주 조금 돌아간다. 레이어 옆면과 종이 단면이 보인다.",
            "en": "The camera orbits the subject by a few degrees, revealing layer side faces and cut edges.",
        },
    },
    "pop_up_reveal": {
        "speed": "fast",
        "easing": "ease_out",
        "label": {"ko": "펼쳐지며 드러나기", "en": "pop-up reveal"},
        "describe": {
            "ko": "접혀 있던 조각이 팝업처럼 펼쳐지며 중심 피사체를 드러낸다. 카메라는 고정, 조각만 움직인다.",
            "en": "A folded piece pops open to reveal the subject; the camera holds still while the piece moves.",
        },
    },
    "rack_focus_layers": {
        "speed": "slow",
        "easing": "ease_in_out",
        "label": {"ko": "레이어 초점 이동", "en": "layer rack focus"},
        "describe": {
            "ko": "초점이 앞 레이어에서 뒤 레이어로 넘어간다. 뒤에 있던 형체가 처음으로 선명해진다.",
            "en": "Focus racks from the near layer to the far one; a shape in the back sharpens for the first time.",
        },
    },
}

#: 고유명사 대응표. LLM 없이 영어(또는 한국어) 대본을 만들 때 주제어를 옮긴다.
#: 긴 표기부터 찾도록 로더가 길이순으로 정렬한다.
GLOSSARY: tuple[tuple[str, str], ...] = (
    ("그리스로마 신화", "Greek and Roman myth"),
    ("크툴루", "Cthulhu"),
    ("러브크래프트", "Lovecraft"),
    ("네크로노미콘", "Necronomicon"),
    ("인스머스", "Innsmouth"),
    ("아캄", "Arkham"),
    ("다곤", "Dagon"),
    ("딥원", "Deep One"),
    ("올림포스", "Olympus"),
    ("판테온", "Pantheon"),
    ("제우스", "Zeus"),
    ("헤라", "Hera"),
    ("아테나", "Athena"),
    ("아폴론", "Apollo"),
    ("아르테미스", "Artemis"),
    ("포세이돈", "Poseidon"),
    ("하데스", "Hades"),
    ("헤라클레스", "Heracles"),
    ("페르세포네", "Persephone"),
    ("데메테르", "Demeter"),
    ("메티스", "Metis"),
    ("메두사", "Medusa"),
    ("미노타우로스", "the Minotaur"),
    ("이카루스", "Icarus"),
    ("판도라", "Pandora"),
    ("트로이", "Troy"),
    ("오디세우스", "Odysseus"),
    ("아킬레우스", "Achilles"),
    ("헬레네", "Helen"),
    ("크로노스", "Cronus"),
    ("가이아", "Gaia"),
    ("티탄", "the Titans"),
    ("뮤즈", "the Muses"),
    ("도깨비", "a dokkaebi"),
    ("구미호", "the nine-tailed fox"),
    ("호랑이", "the tiger"),
    ("해님달님", "the sun and the moon"),
    ("흥부", "Heungbu"),
    ("놀부", "Nolbu"),
    ("콩쥐", "Kongjwi"),
    ("팥쥐", "Patjwi"),
    ("심청", "Simcheong"),
    ("바리데기", "Baridegi"),
    ("단군", "Dangun"),
    ("장승", "jangseung"),
    ("서낭", "seonang"),
    ("처용", "Cheoyong"),
    ("선녀", "the heavenly maiden"),
    ("나무꾼", "the woodcutter"),
    ("도령", "the young scholar"),
    ("각시", "the bride"),
    ("마을", "the village"),
    ("우물", "the well"),
    ("장구", "the janggu"),
    ("피리", "the piri"),
    ("단청", "dancheong"),
    ("한지", "hanji paper"),
    ("먹", "ink"),
    ("심해", "the deep sea"),
    ("심연", "the abyss"),
    ("바다", "the sea"),
    ("고서", "the old book"),
    ("룬", "runes"),
    ("촉수", "tentacles"),
    ("신전", "the temple"),
    ("대리석", "marble"),
    ("금빛", "golden"),
    ("번개", "lightning"),
    ("예언", "prophecy"),
    ("여신", "goddess"),
    ("신", "god"),
    ("왕", "king"),
    ("도시", "city"),
    ("섬", "island"),
    ("밤", "night"),
    ("달", "moon"),
    ("불", "fire"),
    ("문", "door"),
    ("이야기", "tale"),
)

TEMPLATES: dict[str, dict[str, Any]] = {
    # ---------------------------------------------------------------------
    "greek": {
        "label": {"ko": "그리스·올림포스", "en": "Greek Olympus"},
        "tagline": {"ko": "그리스 신화 한 장", "en": "A Greek Myth in Paper"},
        "subject_fallback": {"ko": "이름을 감춘 신", "en": "a name the gods refuse to speak"},
        "title_fallback": {"ko": "이름을 감춘 신", "en": "The God With No Name"},
        "figure": {"ko": "망토를 두른 인물 실루엣", "en": "cloaked figure silhouette", "material": "card", "motion": "sway"},
        "cta": {
            "ko": "새 신화는 매주 한 편, 팔로우에서 이어진다.",
            "en": "A new myth every week — it continues in your feed.",
        },
        "beats": [
            {
                "role": "hook",
                "heads": [
                    {"ko": "조용해진 신들", "en": "The Gods Went Quiet"},
                    {"ko": "믿지 않은 밤", "en": "The Night No One Believed"},
                ],
                "lines": [
                    {"ko": "신들이 조용해졌다. 오늘은 다르다.", "en": "The gods went quiet. Tonight is different."},
                    {"ko": "아무도 믿지 않았다. 그래서 시작됐다.", "en": "No one believed it. That is how it started."},
                ],
                "stage": {
                    "ko": "밤의 올림포스. 겹겹이 쌓인 종이 능선 위로 크림색 달이 뜨고, 그 앞에 인물 하나가 서 있다. 하단 1/3은 비워 둔다.",
                    "en": "Olympus at night: layered paper ridges, a cream moon, one figure standing in front. Keep the lower third clear.",
                },
                "camera": "slow_push_in",
                "mood": "night",
                "parts": ["sky", "far", "mid"],
                "transition": "cut",
                "weight": 0.62,
            },
            {
                "role": "setup",
                "heads": [
                    {"ko": "새겨진 운명", "en": "Carved Fate"},
                    {"ko": "삼킨 이름", "en": "A Name Swallowed"},
                ],
                "lines": [
                    {
                        "ko": "예언은 이미 새겨져 있었다. 그리고 오늘, {subject}.",
                        "en": "The prophecy was already carved. And tonight: {subject_en}.",
                    },
                    {
                        "ko": "모두가 운명을 알고 있었다. 그 이름만은 아무도 말하지 않았다. {subject}.",
                        "en": "Everyone knew the fate. No one said the name aloud: {subject_en}.",
                    },
                ],
                "stage": {
                    "ko": "신전 안. 대리석 기둥 사이로 종이 빛이 비껴 들고, 바닥에 예언이 새겨진 석판 하나가 놓여 있다. 하단 1/3은 비워 둔다.",
                    "en": "Inside the temple: paper light rakes between marble columns, a carved prophecy tablet on the floor. Keep the lower third clear.",
                },
                "camera": "lateral_pan_right",
                "mood": "dusk",
                "parts": ["mid", "near", "props"],
                "transition": "fade",
                "weight": 1.15,
            },
            {
                "role": "rise",
                "heads": [
                    {"ko": "접히는 길", "en": "The Folding Road"},
                    {"ko": "사라지는 계단", "en": "Steps Disappearing"},
                ],
                "lines": [
                    {
                        "ko": "작은 선택 하나가 종이처럼 접히고, 접힌 자리마다 길이 비뚤어진다.",
                        "en": "One small choice folds like paper, and every crease bends the road.",
                    },
                    {
                        "ko": "계단을 오를수록 그림자가 길어졌다. 뒤돌아보면, 계단이 하나씩 사라져 있었다.",
                        "en": "The higher the steps, the longer the shadow. Look back, and one step is gone.",
                    },
                ],
                "stage": {
                    "ko": "계단을 오르는 시점. 기둥이 화면 양옆으로 지나가고, 계단 그림자가 한 칸씩 길어진다. 하단 1/3은 비워 둔다.",
                    "en": "On the steps: columns pass on both sides, the stair shadows lengthen step by step. Keep the lower third clear.",
                },
                "camera": "crane_up",
                "mood": "day",
                "parts": ["sky", "mid", "near"],
                "transition": "fade",
                "weight": 1.1,
            },
            {
                "role": "turn",
                "heads": [
                    {"ko": "등을 돌린 신", "en": "The God Who Turned"},
                    {"ko": "빌려온 금", "en": "Borrowed Gold"},
                ],
                "lines": [
                    {
                        "ko": "가장 믿었던 것이 가장 먼저 등을 돌린다. 그것이 신화의 규칙이다.",
                        "en": "What you trusted most turns away first. That is the rule of myth.",
                    },
                    {
                        "ko": "금빛은 값을 치르지 않고 빌려온 것이다. 신은 언제든 회수할 수 있다.",
                        "en": "Gold is only borrowed, never paid for. A god can take it back anytime.",
                    },
                ],
                "stage": {
                    "ko": "인물의 어깨 너머로 신전이 보인다. 뒤쪽 레이어의 신상이 아주 조금 돌아서 있다. 하단 1/3은 비워 둔다.",
                    "en": "Over the figure's shoulder: the temple, and a statue on the far layer turned a few degrees. Keep the lower third clear.",
                },
                "camera": "orbit_parallax",
                "mood": "dusk",
                "parts": ["far", "mid", "props"],
                "transition": "fade",
                "weight": 1.0,
            },
            {
                "role": "climax",
                "heads": [
                    {"ko": "빛의 탄생", "en": "Born in Light"},
                    {"ko": "갈라진 틈", "en": "The Split"},
                ],
                "lines": [
                    {
                        "ko": "그리고 그 순간, {motif}{motif_ga} 빛을 낸다. 세계의 순서가 다시 매겨진다.",
                        "en": "Then {motif_en} catches the light. The order of the world is redrawn.",
                    },
                    {
                        "ko": "번개가 종이를 뚫고 내려온다. 갈라진 틈에서, 아무도 예상하지 못한 것이 걸어 나온다.",
                        "en": "Lightning punches through the paper. From the split, something unexpected steps out.",
                    },
                ],
                "stage": {
                    "ko": "번개가 화면을 가르고, 갈라진 종이 조각 사이로 금박 조각이 흩날린다. 중심에 인물이 빛을 받는다. 하단 1/3은 비워 둔다.",
                    "en": "Lightning cuts the frame; brass flecks drift between split paper shards; the figure takes the light in the centre. Keep the lower third clear.",
                },
                "camera": "pop_up_reveal",
                "mood": "golden",
                "parts": ["sky", "mid", "props"],
                "transition": "cut",
                "weight": 1.25,
            },
            {
                "role": "resolve",
                "heads": [
                    {"ko": "다음 신화", "en": "The Next Myth"},
                    {"ko": "이름은 남는다", "en": "The Name Remains"},
                ],
                "lines": [
                    {
                        "ko": "신화는 여기서 접힌다. 다음 이름은 당신 몫이다.",
                        "en": "The myth folds here. The next name is yours.",
                    },
                    {
                        "ko": "이야기는 끝나지 않는다. 다음 신화는 다른 이름에서 시작된다.",
                        "en": "The story does not end. The next myth begins with another name.",
                    },
                ],
                "stage": {
                    "ko": "카메라가 물러나며 신전 전체가 작아진다. 하단 1/3은 자막을 위해 비워 두고, 종이 가장자리만 남긴다.",
                    "en": "The camera pulls back until the whole temple shrinks. Keep the lower third for captions, leaving only paper edges.",
                },
                "camera": "slow_pull_out",
                "mood": "night",
                "parts": ["sky", "far", "mid"],
                "transition": "fade",
                "weight": 1.1,
            },
        ],
    },
    # ---------------------------------------------------------------------
    "cthulhu": {
        "label": {"ko": "크툴루·심연", "en": "Cthulhu Abyss"},
        "tagline": {"ko": "심연의 기록", "en": "A Record from the Deep"},
        "subject_fallback": {"ko": "심해에서 올라온 이름", "en": "the name from the deep"},
        "title_fallback": {"ko": "심해의 기록", "en": "A Record from the Deep"},
        "figure": {"ko": "정면을 보는 형체", "en": "a shape facing the frame", "material": "card", "motion": "none"},
        "cta": {
            "ko": "심연은 매주 한 겹씩 깊어진다. 저장해 두어라.",
            "en": "The deep grows one layer every week. Save it.",
        },
        "beats": [
            {
                "role": "hook",
                "heads": [
                    {"ko": "젖은 기록", "en": "The Wet Record"},
                    {"ko": "거꾸로 읽기", "en": "Read Backwards"},
                ],
                "lines": [
                    {"ko": "바다는 기록을 젖은 채로 둔다.", "en": "The sea keeps its records wet."},
                    {"ko": "이 이름은 거꾸로 읽어야 한다.", "en": "This name has to be read backwards."},
                ],
                "stage": {
                    "ko": "심해로 내려가는 시점. 물빛 커튼이 겹겹이 지나가고, 가라앉은 기록 위로 빛이 떨어진다. 하단 1/3은 비워 둔다.",
                    "en": "Descending into the deep: water-light curtains pass in layers, light falling on sunken records. Keep the lower third clear.",
                },
                "camera": "slow_push_in",
                "mood": "aquatic",
                "parts": ["sky", "far", "mid"],
                "transition": "cut",
                "weight": 0.62,
            },
            {
                "role": "setup",
                "heads": [
                    {"ko": "돌아온 배", "en": "The Ship Returned"},
                    {"ko": "젖은 장", "en": "The Wet Page"},
                ],
                "lines": [
                    {
                        "ko": "{subject}. 이 장의 기록은 거기서 시작된다. 배는 돌아왔지만, 선원은 아무도 없었다.",
                        "en": "{Subject_en}. This page begins there. The ship came back with no crew.",
                    },
                    {
                        "ko": "{subject}. 이 이름이 적힌 장은 아직 젖어 있다.",
                        "en": "{Subject_en}. The page bearing that name is still wet.",
                    },
                ],
                "stage": {
                    "ko": "고서가 쌓인 방. 촛불 하나와 젖은 항해 일지가 펼쳐져 있고, 창밖은 안개 보라. 하단 1/3은 비워 둔다.",
                    "en": "A room stacked with old books: one candle, a wet ship log lying open, mist violet outside the window. Keep the lower third clear.",
                },
                "camera": "tilt_down",
                "mood": "mist",
                "parts": ["mid", "near", "props"],
                "transition": "fade",
                "weight": 1.15,
            },
            {
                "role": "rise",
                "heads": [
                    {"ko": "자라는 무늬", "en": "The Growing Pattern"},
                    {"ko": "늘어난 문장", "en": "Extra Lines"},
                ],
                "lines": [
                    {
                        "ko": "물때가 바뀔 때마다 벽에 같은 무늬가 자란다. 아무도 그리지 않았는데.",
                        "en": "With every tide the same pattern grows on the walls. No one drew it.",
                    },
                    {
                        "ko": "고서의 활자는 읽을수록 많아진다. 어제는 없던 문장이 오늘은 세 줄이다.",
                        "en": "The old book has more letters each read. Three lines today that were not there yesterday.",
                    },
                ],
                "stage": {
                    "ko": "벽을 따라 무늬가 자란다. 종이 조각이 벽에서 조금씩 들뜨고, 그림자가 길어진다. 하단 1/3은 비워 둔다.",
                    "en": "A pattern grows along the wall; paper pieces lift slightly off it and shadows lengthen. Keep the lower third clear.",
                },
                "camera": "lateral_pan_left",
                "mood": "aquatic",
                "parts": ["far", "mid", "near"],
                "transition": "fade",
                "weight": 1.1,
            },
            {
                "role": "turn",
                "heads": [
                    {"ko": "관찰당한 자", "en": "The Watched"},
                    {"ko": "아무도 못 나갔다", "en": "No One Got Out"},
                ],
                "lines": [
                    {
                        "ko": "연구자는 기록을 믿으려 했다. 그러나 기록이 먼저 그를 관찰하고 있었다.",
                        "en": "The researcher tried to trust the record. The record had been watching him first.",
                    },
                    {
                        "ko": "도망치는 발소리는 들리지 않는다. 이 바다에서는 아무도 도망치지 못했다.",
                        "en": "You hear no running feet. On this coast, no one ever got away.",
                    },
                ],
                "stage": {
                    "ko": "인물의 어깨 너머. 고서의 활자가 화면 밖을 향해 배열되어 있다. 하단 1/3은 비워 둔다.",
                    "en": "Over the figure's shoulder: the letters in the old book are arranged facing out of the frame. Keep the lower third clear.",
                },
                "camera": "rack_focus_layers",
                "mood": "night",
                "parts": ["mid", "props", "near"],
                "transition": "fade",
                "weight": 1.0,
            },
            {
                "role": "climax",
                "heads": [
                    {"ko": "숨을 쉰다", "en": "It Breathes"},
                    {"ko": "눈을 뜨다", "en": "It Opens Its Eyes"},
                ],
                "lines": [
                    {
                        "ko": "심해의 종이가 천천히 젖어든다. {motif} 아래에서, 무언가가 아주 느리게 숨을 쉰다.",
                        "en": "The deep's paper soaks through. Beneath {motif_en}, something breathes very slowly.",
                    },
                    {
                        "ko": "눈이 뜬다. 종이로 접힌 눈이, 화면 밖을 본다.",
                        "en": "An eye opens. A folded paper eye, looking past the frame.",
                    },
                ],
                "stage": {
                    "ko": "심해의 종이가 젖어 들고, 접힌 조각이 천천히 펼쳐진다. 물빛이 한 번 번쩍인다. 하단 1/3은 비워 둔다.",
                    "en": "The deep's paper soaks through and folded pieces open slowly; the water light flashes once. Keep the lower third clear.",
                },
                "camera": "pop_up_reveal",
                "mood": "aquatic",
                "parts": ["sky", "mid", "props"],
                "transition": "cut",
                "weight": 1.25,
            },
            {
                "role": "resolve",
                "heads": [
                    {"ko": "계속되는 소리", "en": "The Sound Continues"},
                    {"ko": "아직 젖은 장", "en": "Still Wet"},
                ],
                "lines": [
                    {
                        "ko": "당신이 잠든 사이에도, 그 소리는 계속된다.",
                        "en": "The sound goes on while you sleep.",
                    },
                    {
                        "ko": "기록은 여기서 끝나지 않는다. 다음 장은 아직 젖어 있다.",
                        "en": "The record does not end here. The next page is still wet.",
                    },
                ],
                "stage": {
                    "ko": "물이 다시 어두워진다. 화면 아래쪽은 자막을 위해 비워 두고, 종이 가장자리만 남긴다.",
                    "en": "The water darkens again. Keep the lower third for captions, leaving only paper edges.",
                },
                "camera": "slow_pull_out",
                "mood": "night",
                "parts": ["sky", "far", "mid"],
                "transition": "fade",
                "weight": 1.1,
            },
        ],
    },
    # ---------------------------------------------------------------------
    "folktale": {
        "label": {"ko": "한국 전래동화", "en": "Korean Folktale"},
        "tagline": {"ko": "옛이야기 한 장", "en": "An Old Tale in Paper"},
        "subject_fallback": {"ko": "이름 없는 옛이야기", "en": "a house at the edge of the village"},
        "title_fallback": {"ko": "이름 없는 옛이야기", "en": "An Old Tale With No Name"},
        "figure": {"ko": "주인공 종이 인형", "en": "the paper protagonist", "material": "card", "motion": "sway"},
        "cta": {
            "ko": "다음 옛이야기는 팔로우에서 이어진다.",
            "en": "The next old tale is one follow away.",
        },
        "beats": [
            {
                "role": "hook",
                "heads": [
                    {"ko": "옛날 옛적", "en": "Long Ago"},
                    {"ko": "장구 한 장단", "en": "One Drumbeat"},
                ],
                "lines": [
                    {"ko": "옛날 옛적, 어느 마을에.", "en": "Long ago, in a village by the ridge."},
                    {"ko": "장구 한 장단에 이야기가 시작된다.", "en": "One drumbeat, and the tale begins."},
                ],
                "stage": {
                    "ko": "마을 어귀. 보름달 아래 초가집 지붕선과 장승 한 쌍, 마당에는 장구 하나가 놓여 있다. 하단 1/3은 비워 둔다.",
                    "en": "The village edge: thatched roofs and a pair of jangseung under a full moon, one janggu drum in the yard. Keep the lower third clear.",
                },
                "camera": "slow_push_in",
                "mood": "dusk",
                "parts": ["sky", "far", "mid"],
                "transition": "cut",
                "weight": 0.62,
            },
            {
                "role": "setup",
                "heads": [
                    {"ko": "옛이야기 하나", "en": "One Old Tale"},
                    {"ko": "말하지 않은 것", "en": "What Was Unsaid"},
                ],
                "lines": [
                    {
                        "ko": "옛이야기 하나를 꺼낸다. {subject}.",
                        "en": "One old tale, taken down from the shelf: {subject_en}.",
                    },
                    {
                        "ko": "{subject}. 부모는 아이에게 이 이야기를 해 주지 않았다.",
                        "en": "{Subject_en}. The parents never told the children this one.",
                    },
                ],
                "stage": {
                    "ko": "마을 안쪽. 놋그릇과 쌀가마가 놓인 마당, 문틈으로 달빛이 길게 들어온다. 하단 1/3은 비워 둔다.",
                    "en": "Inside the village: a yard with brass bowls and a rice sack, moonlight stretched through the door gap. Keep the lower third clear.",
                },
                "camera": "tilt_down",
                "mood": "night",
                "parts": ["mid", "near", "props"],
                "transition": "fade",
                "weight": 1.15,
            },
            {
                "role": "rise",
                "heads": [
                    {"ko": "닭이 울기 전", "en": "Before the Rooster"},
                    {"ko": "늘어난 그릇", "en": "More Bowls"},
                ],
                "lines": [
                    {
                        "ko": "그런데 그날 밤, 닭이 울기 전에 문이 저절로 열렸다.",
                        "en": "Then that night, before the rooster, the door opened by itself.",
                    },
                    {
                        "ko": "밭에서 주운 것이 집에 닿자, 부엌의 그릇이 하나씩 늘어났다.",
                        "en": "What was picked up in the field came home, and the kitchen bowls multiplied.",
                    },
                ],
                "stage": {
                    "ko": "닭이 울기 전 새벽. 감나무 그림자가 문 앞에 드리우고, 문이 저절로 열린다. 하단 1/3은 비워 둔다.",
                    "en": "Before the rooster: a persimmon-tree shadow falls across the door, and the door opens on its own. Keep the lower third clear.",
                },
                "camera": "lateral_pan_right",
                "mood": "night",
                "parts": ["far", "mid", "near"],
                "transition": "fade",
                "weight": 1.1,
            },
            {
                "role": "turn",
                "heads": [
                    {"ko": "욕심과 웃음", "en": "Greed and Laughter"},
                    {"ko": "잊은 약속", "en": "The Forgotten Promise"},
                ],
                "lines": [
                    {
                        "ko": "욕심을 낸 자는 돌이 되고, 웃음을 준 자는 길을 얻었다.",
                        "en": "The greedy turned to stone; the one who gave a laugh was given a road.",
                    },
                    {
                        "ko": "도깨비는 벌을 주지 않는다. 다만, 약속을 잊은 사람을 데려간다.",
                        "en": "The dokkaebi does not punish. It only takes the one who forgot the promise.",
                    },
                ],
                "stage": {
                    "ko": "마당 한가운데. 호랑이 그림자와 도깨비 형체가 마주 보고, 뒤에 단청 문이 서 있다. 하단 1/3은 비워 둔다.",
                    "en": "Mid-yard: a tiger shadow faces a dokkaebi shape, a dancheong-painted gate behind them. Keep the lower third clear.",
                },
                "camera": "orbit_parallax",
                "mood": "night",
                "parts": ["mid", "near", "props"],
                "transition": "fade",
                "weight": 1.0,
            },
            {
                "role": "climax",
                "heads": [
                    {"ko": "제자리로", "en": "Back in Place"},
                    {"ko": "한 겹 더", "en": "One More Fold"},
                ],
                "lines": [
                    {
                        "ko": "{motif}{motif_ga} 번쩍이자, 세상이 제자리로 돌아왔다. 그러나 대가는 남았다.",
                        "en": "{motif_en_cap} flashes, the world snaps back — and the price remains.",
                    },
                    {
                        "ko": "장구가 멈추는 순간, 모든 것이 종이처럼 접힌다. 펼치면 이야기가 하나 더 있다.",
                        "en": "The drum stops and everything folds like paper. Unfold it, and there is one more tale.",
                    },
                ],
                "stage": {
                    "ko": "먹색 하늘이 갈라지고 종이 조각이 흩날린다. 모든 것이 제자리로 접힌다. 하단 1/3은 비워 둔다.",
                    "en": "The ink-dark sky splits, paper shards drift, and everything folds back into place. Keep the lower third clear.",
                },
                "camera": "pop_up_reveal",
                "mood": "dawn",
                "parts": ["sky", "mid", "props"],
                "transition": "cut",
                "weight": 1.2,
            },
            {
                "role": "resolve",
                "heads": [
                    {"ko": "접히는 이야기", "en": "The Tale Folds"},
                    {"ko": "조용해진 마을", "en": "The Quiet Village"},
                ],
                "lines": [
                    {
                        "ko": "이야기는 여기서 접힌다. 다음 이야기는 당신 몫이다.",
                        "en": "The tale folds here. The next one is yours.",
                    },
                    {
                        "ko": "장구 소리가 멎으면, 마을은 다시 조용해진다.",
                        "en": "When the janggu stops, the village goes quiet again.",
                    },
                ],
                "stage": {
                    "ko": "장구가 한 번 울리고 화면이 접힌다. 하단 1/3은 자막을 위해 비워 둔다.",
                    "en": "One last janggu hit, and the frame folds shut. Keep the lower third for captions.",
                },
                "camera": "slow_pull_out",
                "mood": "day",
                "parts": ["sky", "far", "mid"],
                "transition": "fade",
                "weight": 1.1,
            },
        ],
    },
    # ---------------------------------------------------------------------
    # 팔레트가 template 을 지정하지 않았거나 모르는 이름일 때 쓰는 안전한 기본값.
    "generic": {
        "label": {"ko": "종이인형 이야기", "en": "Paper Tale"},
        "tagline": {"ko": "종이로 만든 짧은 이야기", "en": "A Short Tale in Paper"},
        "subject_fallback": {"ko": "이름 없는 이야기", "en": "a story with no name"},
        "title_fallback": {"ko": "이름 없는 이야기", "en": "A Story With No Name"},
        "figure": {"ko": "종이 인형 하나", "en": "a single paper figure", "material": "card", "motion": "sway"},
        "cta": {"ko": "다음 이야기도 보고 가라.", "en": "Stay for the next one."},
        "beats": [
            {
                "role": "hook",
                "heads": [{"ko": "시작", "en": "It Begins"}],
                "lines": [{"ko": "종이 한 장이 펼쳐진다.", "en": "One sheet unfolds."}],
                "stage": {
                    "ko": "겹친 종이 레이어가 펼쳐지고 중심에 사물 하나가 놓인다. 하단 1/3은 비워 둔다.",
                    "en": "Layered paper opens and a single object sits at the centre. Keep the lower third clear.",
                },
                "camera": "slow_push_in",
                "mood": "day",
                "parts": ["sky", "far", "mid"],
                "transition": "cut",
                "weight": 0.62,
            },
            {
                "role": "setup",
                "heads": [{"ko": "이야기", "en": "The Tale"}],
                "lines": [{"ko": "{subject}. 오늘의 이야기는 여기서 시작된다.", "en": "{Subject_en}. Today's tale starts here."}],
                "stage": {
                    "ko": "사물이 놓인 책상 위, 종이 조각이 주변에 흩어져 있다. 하단 1/3은 비워 둔다.",
                    "en": "A desk with the object and paper scraps around it. Keep the lower third clear.",
                },
                "camera": "lateral_pan_right",
                "mood": "day",
                "parts": ["mid", "near"],
                "transition": "fade",
                "weight": 1.1,
            },
            {
                "role": "rise",
                "heads": [{"ko": "접힌 자리", "en": "The Crease"}],
                "lines": [{"ko": "작은 것이 하나씩 어긋나기 시작한다.", "en": "Small things begin to slip out of place."}],
                "stage": {
                    "ko": "레이어가 조금씩 어긋나고 그림자가 길어진다. 하단 1/3은 비워 둔다.",
                    "en": "Layers shift slightly and shadows lengthen. Keep the lower third clear.",
                },
                "camera": "crane_up",
                "mood": "dusk",
                "parts": ["far", "mid"],
                "transition": "fade",
                "weight": 1.0,
            },
            {
                "role": "climax",
                "heads": [{"ko": "한 번", "en": "Once"}],
                "lines": [{"ko": "그 순간, {motif}{motif_ga} 빛을 낸다.", "en": "In that moment, {motif_en} catches the light."}],
                "stage": {
                    "ko": "접힌 조각이 팝업처럼 펼쳐지며 중심이 드러난다. 하단 1/3은 비워 둔다.",
                    "en": "A folded piece pops open and reveals the centre. Keep the lower third clear.",
                },
                "camera": "pop_up_reveal",
                "mood": "golden",
                "parts": ["mid", "props"],
                "transition": "cut",
                "weight": 1.2,
            },
            {
                "role": "resolve",
                "heads": [{"ko": "접힘", "en": "It Folds"}],
                "lines": [{"ko": "이야기는 여기서 접힌다.", "en": "The tale folds here."}],
                "stage": {
                    "ko": "카메라가 물러나고 종이 가장자리만 남는다. 하단 1/3은 비워 둔다.",
                    "en": "The camera pulls back leaving only paper edges. Keep the lower third clear.",
                },
                "camera": "slow_pull_out",
                "mood": "day",
                "parts": ["sky", "far", "mid"],
                "transition": "fade",
                "weight": 1.0,
            },
        ],
    },
}

#: idea 에 장르 단어가 없고 palette 도 지정되지 않았을 때 쓰는 기본 팔레트.
DEFAULT_PALETTE = "greek_olympus"

#: 팔레트 이름 -> 대본 템플릿 이름. presets/myth_palettes.yaml 의 template 값이 우선이고,
#: 이 표는 YAML 이 없거나 template 키가 빠졌을 때의 안전망이다.
TEMPLATE_BY_PALETTE: dict[str, str] = {
    "greek_olympus": "greek",
    "cthulhu_abyss": "cthulhu",
    "korean_folktale": "folktale",
}


def template_for(palette_name: str | None, declared: str | None = None) -> dict[str, Any]:
    """팔레트에 맞는 대본 템플릿을 돌려준다. 모르는 이름이면 generic."""
    for key in (declared, TEMPLATE_BY_PALETTE.get((palette_name or "").strip().lower())):
        if key and key in TEMPLATES:
            return TEMPLATES[key]
    return TEMPLATES["generic"]


def beat_roles(scene_count: int) -> tuple[str, ...]:
    """컷 수(5~6)에 맞는 비트 순서. 그 밖의 값은 ValueError."""
    if scene_count == 6:
        return BEAT_ROLES_6
    if scene_count == 5:
        return BEAT_ROLES_5
    raise ValueError(f"컷 수는 5 또는 6이어야 합니다: {scene_count}")
