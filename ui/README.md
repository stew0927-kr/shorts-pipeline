# 쇼츠 스튜디오 · UI 프로토타입

`shorts-pipeline`의 `story.json`을 씬 카드로 편집하고, 9:16 프리뷰에서 자막·컷을
직접 만지고, 언어별 MP4로 내보내는 흐름의 **정적 프로토타입**입니다.

```bash
cd ui
python3 -m http.server 8099
# http://localhost:8099
```

`index.html`을 파일로 바로 열어도 됩니다(모듈·fetch 없음).

- 디자인 토큰: `tokens.css`
- 컴포넌트: `components.css`
- 웹 3단 / 모바일(≤768px) 레이아웃: `styles.css`
- 샘플 데이터·인터랙션: `app.js`
- 전체 명세: [`../docs/ui-ux-spec.md`](../docs/ui-ux-spec.md)

이 데모는 파이프라인을 호출하지 않습니다. 컷 아트는 렌더러 산출물 자리를 대신하는
인라인 SVG이고, `컷 다시 뽑기`·`MP4 내보내기`는 진행 과정을 흉내 냅니다.
