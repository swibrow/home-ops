# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
# Source lives next to this file; bump the version to publish a new tag.
ARG FAMILY_HOME_VERSION=0.4.3

FROM node:26.15.1-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS base
WORKDIR /app
RUN npm install --global bun@1.3.14
COPY package.json bun.lock ./

# Its own stage so a source change reuses the cached production node_modules layer.
# better-sqlite3 (pulled in by @actual-app/api) needs its prebuilt binary for this node ABI.
FROM base AS prod-deps
RUN bun install --production --frozen-lockfile --ignore-scripts \
    && npm rebuild better-sqlite3

FROM base AS build
RUN bun install --frozen-lockfile --ignore-scripts
COPY . .
RUN bun run build

FROM node:26.15.1-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e
ENV NODE_ENV=production HOST=0.0.0.0 PORT=8080 CONFIG_PATH=/config/config.yaml ACTUAL_DATA_DIR=/tmp/actual
WORKDIR /app
COPY --from=build /app/package.json ./
COPY --from=prod-deps /app/node_modules ./node_modules
COPY --from=build /app/dist ./dist
USER 2000:2000
EXPOSE 8080
ARG FAMILY_HOME_VERSION
ENV APP_VERSION=$FAMILY_HOME_VERSION
CMD ["node", "dist/server/entry.mjs"]
