FROM node:22-alpine

RUN corepack enable && corepack prepare pnpm@9.15.0 --activate

WORKDIR /workspace

COPY package.json pnpm-workspace.yaml tsconfig.base.json ./
COPY apps/web/package.json apps/web/package.json
COPY packages/design-tokens/package.json packages/design-tokens/package.json
COPY packages/shared-types/package.json packages/shared-types/package.json

RUN pnpm install

COPY packages/design-tokens packages/design-tokens
COPY packages/shared-types packages/shared-types
COPY apps/web apps/web

EXPOSE 5173

CMD ["pnpm", "--filter", "@connect/web", "dev", "--host", "0.0.0.0", "--port", "5173"]
