FROM ubuntu:22.04 AS base
ARG UBUNTU_MIRROR
ARG PIP_INDEX_URL
ENV MPLBACKEND=Agg MPLCONFIGDIR=/tmp/matplotlib PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
WORKDIR /XPlayer
RUN if [ -n "$UBUNTU_MIRROR" ]; then \
        sed -i -E "s#http://(archive|security)\.ubuntu\.com/ubuntu#$UBUNTU_MIRROR#g" /etc/apt/sources.list; \
    fi && \
    apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ca-certificates python3 python3-venv && \
    rm -rf /var/lib/apt/lists/* && \
    useradd --create-home --uid 1000 --shell /bin/bash xplayer && \
    install -d -o xplayer -g xplayer result
COPY requirements-figures.txt LICENSE ./
RUN python3 -m venv .venv && .venv/bin/pip install -r requirements-figures.txt && .venv/bin/pip check

FROM base AS figures
COPY script/plot/ script/plot/
COPY archive/ archive/
USER xplayer
ENTRYPOINT ["./script/plot/render_all_figures.py", "--result-root", "archive"]

FROM base AS experiments
ARG XPLAYER_BUILD_JOBS=1
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        build-essential cmake git libevent-dev libxml2-dev libcunit1-dev libssl-dev \
        openssl protobuf-compiler libprotobuf-dev iproute2 iptables util-linux procps \
        time sudo tini pkg-config ffmpeg curl && \
    rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN .venv/bin/pip install --timeout 90 --retries 4 -r requirements.txt && .venv/bin/pip check
COPY CMakeLists.txt install.sh ./
COPY src/ src/
COPY script/run_test.py script/
COPY script/tests/ script/tests/
COPY script/experiments/ script/experiments/
COPY third_party/ third_party/
COPY models/ models/
COPY video_resources/source_catalog.json video_resources/
RUN ./install.sh --skip-apt --skip-media --skip-submodules && \
    rm -f build/server.key build/server.crt && \
    install -d -o xplayer -g xplayer video_resources/bbb && \
    chown xplayer:xplayer build video_resources && \
    printf 'xplayer ALL=(root) NOPASSWD: /usr/bin/unshare\n' > /etc/sudoers.d/xplayer && \
    chmod 440 /etc/sudoers.d/xplayer && visudo -cf /etc/sudoers.d/xplayer
COPY script/gamora_training/ script/gamora_training/
ARG XPLAYER_UID=1000
# Containers on the offline network have no DNS entry for their hostname.
RUN printf '%s\n' 'Defaults !fqdn' \
        'xplayer ALL=(root) NOPASSWD: /XPlayer/build/player/player, /XPlayer/build/player/player_debug, /usr/bin/pkill, /usr/bin/kill' \
        'xplayer ALL=(root) NOPASSWD: /usr/bin/env XQC_*, /usr/bin/time -f *' \
        >> /etc/sudoers.d/xplayer && \
    visudo -cf /etc/sudoers.d/xplayer && \
    if [ "$XPLAYER_UID" != 1000 ]; then \
        test "$XPLAYER_UID" -gt 0 && usermod -u "$XPLAYER_UID" xplayer && \
        chown xplayer build result video_resources video_resources/bbb; \
    fi
COPY --chmod=755 script/docker/entrypoint.sh /usr/local/bin/xplayer
USER xplayer
ENTRYPOINT ["xplayer"]
CMD ["--help"]
