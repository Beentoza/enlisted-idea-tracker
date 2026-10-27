#!/bin/bash

set -e

cd /root/ForumStatistic

git fetch origin master
git reset --hard origin/master

source venv/bin/activate
pip install -r requirements.txt -q

echo "Forum Statistic: server code updated to origin/master (nothing started)."
