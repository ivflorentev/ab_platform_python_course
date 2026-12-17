#!/usr/bin/env bash
# Compatibility with the original Linux installation command.
exec bash "$(dirname "$0")/linux/install.sh" "$@"
