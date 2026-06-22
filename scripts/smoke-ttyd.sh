#!/usr/bin/env bash
# M0: prove browser terminal -> robot shell, end to end. Run ON the robot. Throwaway.
set -euo pipefail

docker run --rm -p 7681:7681 tsl0922/ttyd ttyd -W bash
echo "Open http://<this-robot-tailnet-ip>:7681 in a browser."
