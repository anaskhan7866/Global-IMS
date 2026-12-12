#!/usr/bin/env bash
# Render build step: install packages, then bring the database schema up to date
# and make sure the admin account exists (password from the ADMIN_PASSWORD env var).
set -o errexit

pip install -r requirements.txt
python -m app.cli init
