FROM --platform=$BUILDPLATFORM node:24.22.1-alpine@sha256:06d7adf3e0ef61a13f1d28682726366f97a15aa1888c934d3ecec86c33918b53 AS build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . ./

ARG VITE_API_URL
ENV VITE_API_URL=${VITE_API_URL}

RUN npm run build

FROM alpine:3.25

ENV CSP_CONNECT_SRC="'self'" \
    BACKEND_UPSTREAM="backend:8000" \
    BROWSER_PROXY_UPLOAD_MAX_BODY_SIZE="5g"
# Both package architectures must invalidate the upgrade layer independently
# of the base image tag when Alpine publishes security fixes.
ADD https://dl-cdn.alpinelinux.org/alpine/v3.25/main/x86_64/APKINDEX.tar.gz /tmp/alpine-index/main-amd64.tar.gz
ADD https://dl-cdn.alpinelinux.org/alpine/v3.25/main/aarch64/APKINDEX.tar.gz /tmp/alpine-index/main-arm64.tar.gz
ADD https://dl-cdn.alpinelinux.org/alpine/v3.25/community/x86_64/APKINDEX.tar.gz /tmp/alpine-index/community-amd64.tar.gz
ADD https://dl-cdn.alpinelinux.org/alpine/v3.25/community/aarch64/APKINDEX.tar.gz /tmp/alpine-index/community-arm64.tar.gz
RUN apk upgrade --no-cache \
    && apk add --no-cache 'busybox>=1.38.0-r2' 'libexpat>=2.8.5-r0' gettext-envsubst nginx \
    && ln -sf /dev/stderr /var/log/nginx/error.log \
    && ln -sf /dev/stdout /var/log/nginx/access.log \
    && rm -rf /tmp/alpine-index
COPY nginx.conf.template /etc/nginx/bucketreef.conf.template
COPY security-headers.conf /etc/nginx/bucketreef-security-headers.conf
COPY docker-entrypoint.sh /usr/local/bin/bucketreef-entrypoint
COPY --from=build /app/dist /usr/share/nginx/html
RUN chmod 0755 /usr/local/bin/bucketreef-entrypoint

USER 101:101

EXPOSE 8080

ENTRYPOINT ["/usr/local/bin/bucketreef-entrypoint"]
