#!/bin/bash
# Серверный скрипт деплоя Forum Statistic. Лежит на VPS: /root/ForumStatistic/deploy.sh
# Дёргается GitHub Actions по SSH при каждом push в master (.github/workflows/deploy.yml).
#
# ВАЖНО: проект в стадии тестирования — здесь СОЗНАТЕЛЬНО НЕТ запуска main.py,
# нет systemd-сервиса и нет миграций. Скрипт только синхронизирует код и зависимости.
# Всё, что гоняет краулер/LLM, запускается руками с сервера или с ПК.

set -e

cd /root/ForumStatistic

# Забираем свежий код и жёстко приводим рабочую копию к origin/master
git fetch origin master
git reset --hard origin/master

# Виртуалка на сервере + зависимости
source venv/bin/activate
pip install -r requirements.txt -q

# --- Миграции: ВЫКЛЮЧЕНЫ намеренно ---------------------------------------
# База на VPS залита дампом (posts/topics пустые) и стоит на той же ревизии
# alembic, что и локальная. Если добавишь модель и захочешь катить схему
# деплоем — раскомментируй строку ниже:
# python -m database.init_db
# -------------------------------------------------------------------------

echo "Forum Statistic: код на сервере обновлён до origin/master (ничего не запущено)."
