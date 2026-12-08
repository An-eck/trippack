"""Асинхронна взаємодія сервісів через RabbitMQ.
Обмінник типу topic «trippack.events»; ключ маршрутизації — тип події (напр. «list.created»).
Публікація стійка до тимчасової недоступності брокера: подія записується в лог і не ламає запит."""
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Iterable

import pika

RABBIT_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/%2F")
EXCHANGE = "trippack.events"
log = logging.getLogger("events")


def _connect() -> pika.BlockingConnection:
    return pika.BlockingConnection(pika.URLParameters(RABBIT_URL))


def publish(event_type: str, payload: dict, source: str) -> bool:
    body = json.dumps({
        "type": event_type,
        "source": source,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "data": payload,
    })
    try:
        conn = _connect()
        ch = conn.channel()
        ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
        ch.basic_publish(EXCHANGE, event_type, body,
                         pika.BasicProperties(content_type="application/json", delivery_mode=2))
        conn.close()
        return True
    except Exception as exc:  # брокер недоступний — не ламаємо основну операцію
        log.warning("event %s not published: %s", event_type, exc)
        return False


def start_consumer(queue: str, bindings: Iterable[str], handler: Callable[[dict], None]) -> threading.Thread:
    """Запускає споживача у фоновому потоці з автоматичним перепідключенням."""
    def run():
        while True:
            try:
                conn = _connect()
                ch = conn.channel()
                ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
                ch.queue_declare(queue, durable=True)
                for key in bindings:
                    ch.queue_bind(queue, EXCHANGE, routing_key=key)
                ch.basic_qos(prefetch_count=10)

                def on_message(channel, method, _props, body):
                    try:
                        handler(json.loads(body))
                        channel.basic_ack(method.delivery_tag)
                    except Exception as exc:
                        log.exception("handler failed: %s", exc)
                        channel.basic_nack(method.delivery_tag, requeue=False)

                ch.basic_consume(queue, on_message)
                ch.start_consuming()
            except Exception as exc:
                log.warning("consumer %s reconnecting: %s", queue, exc)
                time.sleep(5)

    t = threading.Thread(target=run, name=f"consumer-{queue}", daemon=True)
    t.start()
    return t
