# MineOpt Pro Frontend Dockerfile (Multi-stage build)

# Stage 1: Build (Node 22 LTS)
FROM node:22-alpine AS builder

WORKDIR /app

# Copy package files
COPY package*.json ./

# Install dependencies
RUN npm ci

# Copy source code
COPY . .

# Build the application
RUN npm run build

# Stage 2: Production (pinned stable, non-root)
FROM nginxinc/nginx-unprivileged:1.28-alpine

# Copy built assets from builder
COPY --from=builder /app/dist /usr/share/nginx/html

# Copy nginx configuration and dynamic outer-proxy realip entrypoint hook
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY docker-entrypoint.d/15-mineopt-realip.sh /docker-entrypoint.d/15-mineopt-realip.sh
RUN chmod +x /docker-entrypoint.d/15-mineopt-realip.sh && touch /tmp/mineopt-realip.conf

# Expose unprivileged port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD wget --quiet --tries=1 --spider http://127.0.0.1:8080/health || exit 1

# Start nginx
CMD ["nginx", "-g", "daemon off;"]
