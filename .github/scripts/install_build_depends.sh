#!/usr/bin/env bash

sudo apt-get update

sudo apt-get -y install \
    build-essential \
    debhelper \
    devscripts \
    dh-python \
    distro-info \
    pybuild-plugin-pyproject \
    python3 \
    python3-setuptools \
    wget
