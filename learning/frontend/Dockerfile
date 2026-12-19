# ---------- build stage ----------
FROM node:20-alpine AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# ---------- runtime stage ----------
FROM nginx:1.31-alpine
RUN addgroup -S learnova 2>/dev/null || true
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist/learnova-hub-frontend/browser/ /usr/share/nginx/html/
EXPOSE 80
HEALTHCHECK --interval=15s --timeout=3s --retries=3 \
  CMD wget -qO- http://localhost/ >/dev/null || exit 1
