# syntax=docker/dockerfile:1

# ── Builder: install deps + produce the Next.js production build ───────────────
FROM node:24-slim AS builder
WORKDIR /app

# Deps first (cached layer). Use `npm install` (not `npm ci`): the macOS-generated lock omits
# linux-only optional native deps (Tailwind v4 `oxide` wasm-runtime: @emnapi/*), which `npm ci`
# rejects. `npm install` resolves the platform-correct tree from the same lock.
COPY package.json package-lock.json ./
RUN npm install --no-audit --no-fund

# App source (schema.d.ts is committed, so no gen:api needed at build time).
COPY . .

# NEXT_PUBLIC_* are inlined at build time — the BROWSER calls this URL, so it must be the
# host-reachable API address (default :8000; override via build arg for other host ports).
ARG NEXT_PUBLIC_API_BASE=http://localhost:8000
ENV NEXT_PUBLIC_API_BASE=$NEXT_PUBLIC_API_BASE
RUN npm run build

# ── Runtime: serve the production build ───────────────────────────────────────
FROM node:24-slim AS runtime
ENV NODE_ENV=production
ENV HOSTNAME=0.0.0.0
ENV PORT=3000
WORKDIR /app
# Next standalone output: a minimal server + only the needed node_modules.
COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static
COPY --from=builder /app/public ./public
EXPOSE 3000
CMD ["node", "server.js"]
