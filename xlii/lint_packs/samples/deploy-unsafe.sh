#!/bin/bash
cd /srv/app
rm -rf build
set -e
make build
