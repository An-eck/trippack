FROM nginx:1.27-alpine
COPY gateway/nginx.conf /etc/nginx/nginx.conf
COPY --chmod=755 gateway/40-resolver.sh /docker-entrypoint.d/40-resolver.sh
COPY frontend/ /usr/share/nginx/html/
