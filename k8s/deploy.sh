#!/bin/sh
# Розгортання в k3s: збірка образів, імпорт у containerd k3s, застосування маніфестів.
set -e
cd "$(dirname "$0")/.."
for s in auth packing catalog analytics weather; do docker build -t trippack/$s:1.0 services/$s; done
docker build -t trippack/gateway:1.0 -f gateway/Dockerfile .
for s in auth packing catalog analytics weather gateway; do docker save trippack/$s:1.0 | sudo k3s ctr images import -; done
kubectl apply -f k8s/00-namespace.yaml
kubectl -n trippack create configmap grafana-datasources --from-file=infra/grafana/provisioning/datasources --dry-run=client -o yaml | kubectl apply -f -
kubectl -n trippack create configmap grafana-dashboards --from-file=infra/grafana/provisioning/dashboards --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f k8s/
kubectl -n trippack rollout status deploy/packing
echo "Відкрийте http://trippack.local (додайте trippack.local у /etc/hosts на IP вузла k3s)"
