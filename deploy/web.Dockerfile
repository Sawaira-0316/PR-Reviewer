# The public entrance: the dashboard's built files and Caddy, in one small image.
# Build context is the repository root (see docker-compose.prod.yml).

FROM node:24-slim AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
# No VITE_API_BASE: the page calls the API on its own address (/api/v1/...).
RUN npm run build

FROM caddy:2-alpine
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
