#!/bin/sh
set -eu
mkdir -p /data
chown app:app /data
exec runuser -u app -- python /app/bot.py
