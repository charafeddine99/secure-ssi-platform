FROM node:20-alpine@sha256:fb4cd12c85ee03686f6af5362a0b0d56d50c58a04632e6c0fb8363f609372293 AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
# Empty = same-origin /api through this image's nginx proxy (recommended).
ARG VITE_API_BASE_URL=
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
# WP-33 on-device face/liveness prototype: off by default. When on, the model is fetched and its SHA-256 checked.
ARG VITE_FACE_PROTOTYPE_ENABLED=false
ENV VITE_FACE_PROTOTYPE_ENABLED=${VITE_FACE_PROTOTYPE_ENABLED}
RUN if [ "$VITE_FACE_PROTOTYPE_ENABLED" = "true" ]; then node scripts/fetch-face-model.mjs; fi
RUN npm run lint
RUN npm run build

FROM nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10
ARG VITE_API_BASE_URL=
COPY nginx.conf /etc/nginx/conf.d/default.conf
# Temporary files under /tmp (http context; conf.d is included inside http {}).
COPY nginx-unprivileged.conf /etc/nginx/conf.d/00-unprivileged.conf
# Allow the browser to call only this origin besides itself (CSP connect-src).
RUN API_ORIGIN="$(echo "$VITE_API_BASE_URL" | sed -E 's#^(https?://[^/]+).*#\1#')" \
    && sed -i "s#__API_ORIGIN__#${API_ORIGIN}#" /etc/nginx/conf.d/default.conf
# Run as the image's unprivileged nginx user (uid 101): no "user" switch and the PID file under
# /tmp, so the rest of the filesystem can be mounted read-only.
RUN sed -i -e '/^user /d' -e 's#^pid .*#pid /tmp/nginx.pid;#' /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
USER 101:101
# An unprivileged port: binding 80 would need root or NET_BIND_SERVICE.
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=5s --retries=5 CMD wget -q --spider http://127.0.0.1:8080/ || exit 1
CMD ["nginx", "-g", "daemon off;"]
