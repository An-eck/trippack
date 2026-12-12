#!/bin/sh
# Підставляє DNS-резолвер контейнера та суфікс імен сервісів у nginx.conf перед запуском nginx.
set -e
RESOLVER="${NGINX_RESOLVER:-$(awk '/^nameserver/{print $2; exit}' /etc/resolv.conf)}"
sed -i "s/__RESOLVER__/${RESOLVER}/; s/__SUFFIX__/${SVC_SUFFIX:-}/g" /etc/nginx/nginx.conf
echo "gateway: resolver=${RESOLVER} suffix=${SVC_SUFFIX:-<none>}"
