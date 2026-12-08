ARG BASE_REGISTRY=public.ecr.aws/docker/library
FROM ${BASE_REGISTRY}/node:22-alpine AS deps
WORKDIR /app
RUN corepack enable && corepack prepare pnpm@10.14.0 --activate
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

FROM deps AS build
COPY . .
ENV NEXT_TELEMETRY_DISABLED=1
# NEXT_PUBLIC_* values are inlined into the client bundle at build time, so they must be
# build args: setting them on the running container has no effect.
ARG NEXT_PUBLIC_API_GATEWAY_URL
ARG NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF
ARG NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REPO
ARG NEXT_PUBLIC_ORGS_ENABLED
ENV NEXT_PUBLIC_API_GATEWAY_URL=$NEXT_PUBLIC_API_GATEWAY_URL \
    NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF=$NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF \
    NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REPO=$NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REPO \
    NEXT_PUBLIC_ORGS_ENABLED=$NEXT_PUBLIC_ORGS_ENABLED
RUN pnpm build

FROM ${BASE_REGISTRY}/node:22-alpine AS final
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

RUN addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nextjs

COPY --from=build /app/public ./public
COPY --from=build --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=build --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs
EXPOSE 3000
ENV HOSTNAME=0.0.0.0
CMD ["node", "server.js"]
