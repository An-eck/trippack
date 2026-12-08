#!/bin/sh
# Копіює спільні модулі (security, db, events, metrics) у кожен сервіс,
# щоб кожен образ збирався незалежно (окремий контекст збірки на сервіс).
for s in auth packing catalog analytics; do cp services/_common/*.py services/$s/app/; done
