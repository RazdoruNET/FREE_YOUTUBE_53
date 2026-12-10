# Прокси Free YouTube 53 в контейнере.
#
# Сборка:  docker build -t free-youtube-53-proxy .
# Запуск:  docker run --rm -p 127.0.0.1:8443:8443 -v fyt-certs:/data free-youtube-53-proxy
#
# Контейнер ничего не пишет в образ: сертификаты живут в томе /data.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    YT_PROXY_LISTEN_HOST=0.0.0.0 \
    YT_PROXY_INTERNAL_HOST=127.0.0.1 \
    YT_PROXY_PORT=8443 \
    YT_PROXY_INTERNAL_PORT=8444 \
    YT_PROXY_CERTS_DIR=/data/certs

WORKDIR /app
COPY proxy.py /app/proxy.py

# Отдельный пользователь: прокси не нужны права root, а каталог сертификатов
# должен быть записываемым для генерации ЦС при первом старте.
RUN useradd --system --uid 10001 --home-dir /data --shell /usr/sbin/nologin fyt \
    && mkdir -p /data/certs \
    && chown -R fyt:fyt /data /app

USER fyt
VOLUME ["/data"]
EXPOSE 8443

# Порт слушает сам прокси; проверяем TCP-подключением, чтобы не тянуть curl.
HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD ["python", "-c", "import socket,sys; s=socket.socket(); s.settimeout(3); sys.exit(0 if s.connect_ex(('127.0.0.1', 8443)) == 0 else 1)"]

ENTRYPOINT ["python", "/app/proxy.py"]
