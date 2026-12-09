FROM golang:1.26.11-alpine@sha256:ecb67f987aa1a57794c91d19ade7ae0209f2f0f5496aaef9e6ae85ddf92d02ab AS supercronic-build
ARG SUPERCRONIC_VERSION=v0.2.49
RUN CGO_ENABLED=0 GOBIN=/out \
    go install -ldflags "-X main.Version=${SUPERCRONIC_VERSION}" \
    "github.com/aptible/supercronic@${SUPERCRONIC_VERSION}"

FROM alpine:3.24.1

RUN apk upgrade --no-cache \
    && apk add --no-cache ca-certificates 'curl>=8.23.0-r0' 'libcurl>=8.23.0-r0' tzdata 'brotli-libs>=1.2.1-r0' \
        'busybox>=1.37.0-r32' 'ssl_client>=1.37.0-r32' 'libcrypto3>=3.5.10-r0' 'libssl3>=3.5.10-r0' \
    && addgroup -g 10001 -S scheduler \
    && adduser -u 10001 -S -D -H -G scheduler scheduler

COPY --from=supercronic-build /out/supercronic /usr/local/bin/supercronic

COPY --chown=10001:10001 ops/cron /opt/cron
COPY --chown=10001:10001 scheduler/entrypoint.sh /usr/local/bin/scheduler-entrypoint
RUN chmod 0755 /usr/local/bin/supercronic /usr/local/bin/scheduler-entrypoint /opt/cron/*.sh

USER 10001:10001

ENTRYPOINT ["/usr/local/bin/scheduler-entrypoint"]
