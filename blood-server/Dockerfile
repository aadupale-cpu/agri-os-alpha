# Multi-arch self-hostable Docker image for Offline-First Agricultural OS (Blood 0.0.26)
# Works natively on Linux (amd64/arm64), Windows (Docker Desktop), and macOS (Apple Silicon arm64 / Intel amd64)
FROM ubuntu:24.04 AS builder

ARG TARGETARCH
ARG BLOOD_VER=0.0.26
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl git clang lld tar xz-utils \
    && rm -rf /var/lib/apt/lists/*

RUN set -eu; \
    arch="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    case "${arch}" in \
      amd64) host="linux-x86_64" ;; \
      arm64) host="linux-arm64" ;; \
      *) echo "Unsupported architecture: ${arch}" >&2; exit 1 ;; \
    esac; \
    archive="blood-${BLOOD_VER}-${host}.tar.gz"; \
    base="https://github.com/anomalyco/blood/releases/download/v${BLOOD_VER}"; \
    mkdir -p /opt/blood /tmp/blood-dl; \
    curl -fsSL "${base}/${archive}" -o "/tmp/blood-dl/${archive}"; \
    curl -fsSL "${base}/SHA256SUMS.txt" -o "/tmp/blood-dl/SHA256SUMS.txt"; \
    (cd /tmp/blood-dl && grep "  ${archive}$" SHA256SUMS.txt > archive.sha256 && sha256sum -c archive.sha256); \
    tar -xzf "/tmp/blood-dl/${archive}" -C /opt/blood; \
    rm -rf /tmp/blood-dl; \
    chmod +x /opt/blood/blood /opt/blood/bin/blood 2>/dev/null || true; \
    test -x /opt/blood/blood && test -s /opt/blood/std-store/sysroot.k2

ENV PATH="/opt/blood/bin:/opt/blood:${PATH}"
ENV BLOOD_CC="/usr/bin/clang"
ENV BLOOD_GIT="/usr/bin/git"
ENV BLOOD_CPU="generic"

WORKDIR /src
COPY blood-core/ /src/blood-core/
COPY blood-server/ /src/blood-server/
COPY package.lock /src/package.lock
RUN printf 'Workspace {\n    members: ["blood-core", "blood-server"]\n    toolchain: "0.0.26"\n    grants: [\n        Grant { via: ["http", "schedule"], caps: [.Clock] }\n        Grant { via: ["http", "tls"], caps: [.Fs] }\n        Grant { via: ["http", "tls.io"], caps: [.Fs, .Net] }\n    ]\n}\n' > /src/workspace.blood

RUN blood pkg lock && blood check && blood test && blood build agri_server.main --release -o /usr/local/bin/agri-os-server

FROM ubuntu:24.04 AS runtime
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r agrios && useradd -r -g agrios -u 10001 agrios \
    && mkdir -p /data \
    && chown -R agrios:agrios /data

COPY --from=builder --chmod=0755 /usr/local/bin/agri-os-server /usr/local/bin/agri-os-server

ENV PORT=8080
ENV AGRI_DB_PATH=/data/agri_os.sqlite
EXPOSE 8080
VOLUME ["/data"]

USER agrios

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8080/health || exit 1

ENTRYPOINT ["/usr/local/bin/agri-os-server"]
