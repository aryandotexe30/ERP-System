#!/bin/sh
# Vercel runs this at each deployment. It puts the modules' pages and scripts next to those of apps/web, so that
# Vercel's network sends them instead of Python. Anything else under /modules still goes to Python.
set -eu
cd "$(dirname "$0")/.."
out="${1:-apps/web}/modules"
for files in packages/modules/*/static; do
  module="$(basename "$(dirname "$files")")"
  mkdir -p "$out/$module"
  cp -R "$files/." "$out/$module/"
done
