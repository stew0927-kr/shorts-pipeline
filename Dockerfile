# syntax=docker/dockerfile:1
# ---------------------------------------------------------------------------
# shorts-pipeline — API 서버 + 렌더 파이프라인 이미지
#
#   docker build -t shorts-pipeline .
#   docker run --rm -p 8000:8000 \
#     -v "$PWD/data/projects:/data/projects" \
#     -v "$PWD/data/output:/app/output" \
#     -e SHORTS_CORS_ALLOW_ORIGINS=http://localhost:5173 \
#     shorts-pipeline
#
# - ffmpeg(libass 포함)와 한글 폰트(Noto CJK)를 넣어 자막·합성이 바로 돈다.
# - papercraft(2.5D) 는 Node/Playwright 가 필요해 이 이미지에 넣지 않는다. 프로필이
#   papercraft 면 어댑터가 fallback(simple_card)로 그리고 경고를 남긴다.
# - 프로젝트/산출물은 볼륨으로 뺀다(SHORTS_PROJECTS_DIR=/data/projects, output=/app/output).
# ---------------------------------------------------------------------------
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# ffmpeg(자막 libass 포함) + 한글 폰트. Debian slim 의 ffmpeg 는 libass 를 포함한다.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/*

# 의존성 먼저 설치해 코드 변경 때 레이어 캐시를 재사용한다.
COPY requirements.txt requirements-server.txt ./
RUN python -m pip install --upgrade pip \
 && python -m pip install -r requirements.txt -r requirements-server.txt

COPY . .

# 비루트 사용자로 실행한다. /data 는 사용자가 붙이는 볼륨 자리다.
RUN mkdir -p /data/projects /app/output /app/build \
 && useradd --create-home --uid 10001 shorts \
 && chown -R shorts:shorts /app /data

USER shorts
ENV SHORTS_PROJECTS_DIR=/data/projects

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

CMD ["uvicorn", "src.server.app:app", "--host", "0.0.0.0", "--port", "8000"]
