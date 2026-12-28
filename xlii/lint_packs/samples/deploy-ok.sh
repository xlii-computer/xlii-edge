#!/bin/bash
set -e
cd /srv/app
rm -rf build
make build
