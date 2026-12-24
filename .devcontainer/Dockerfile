FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm
# The image ships a Yarn apt source whose signing key has expired, which breaks every `apt-get update`
# (including the Docker-in-Docker install). Saras does not need Yarn.
RUN rm -f /etc/apt/sources.list.d/yarn.list
