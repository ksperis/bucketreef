FROM golang:1.26.12-alpine@sha256:4d2cf55d41880773be5cf6ad35fbdd53d3555d44e476a7892594482eac973bbe AS supercronic-build
ARG SUPERCRONIC_VERSION=v0.2.49
RUN CGO_ENABLED=0 GOBIN=/out \
    go install -ldflags "-X main.Version=${SUPERCRONIC_VERSION}" \
    "github.com/aptible/supercronic@${SUPERCRONIC_VERSION}"

FROM alpine:3.25

# Invalidate the upgrade layer when either architecture receives security updates.
ADD https://dl-cdn.alpinelinux.org/alpine/v3.25/main/x86_64/APKINDEX.tar.gz /tmp/alpine-index/main-amd64.tar.gz
ADD https://dl-cdn.alpinelinux.org/alpine/v3.25/main/aarch64/APKINDEX.tar.gz /tmp/alpine-index/main-arm64.tar.gz
ADD https://dl-cdn.alpinelinux.org/alpine/v3.25/community/x86_64/APKINDEX.tar.gz /tmp/alpine-index/community-amd64.tar.gz
ADD https://dl-cdn.alpinelinux.org/alpine/v3.25/community/aarch64/APKINDEX.tar.gz /tmp/alpine-index/community-arm64.tar.gz
RUN apk upgrade --no-cache \
    && apk add --no-cache ca-certificates 'curl>=8.23.0-r0' 'libcurl>=8.23.0-r0' tzdata 'brotli-libs>=1.2.1-r0' \
        'busybox>=1.38.0-r2' 'busybox-binsh>=1.38.0-r2' 'ssl_client>=1.38.0-r2' \
        'libcrypto3>=3.5.10-r0' 'libssl3>=3.5.10-r0' \
    && rm -rf /tmp/alpine-index \
    && addgroup -g 10001 -S scheduler \
    && adduser -u 10001 -S -D -H -G scheduler scheduler

COPY --from=supercronic-build /out/supercronic /usr/local/bin/supercronic

COPY --chown=10001:10001 ops/cron /opt/cron
COPY --chown=10001:10001 backend/app/internal_cron/jobs.def /opt/cron/jobs.def
COPY --chown=10001:10001 scheduler/entrypoint.sh /usr/local/bin/scheduler-entrypoint
RUN chmod 0755 /usr/local/bin/supercronic /usr/local/bin/scheduler-entrypoint /opt/cron/*.sh

USER 10001:10001

ENTRYPOINT ["/usr/local/bin/scheduler-entrypoint"]
