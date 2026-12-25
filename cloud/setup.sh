#!/bin/bash
# Da incollare nel campo "Setup script" dell'ambiente cloud di Claude Code.
set -e
apt-get update -qq
apt-get install -y -qq ffmpeg fonts-montserrat fonts-liberation
pip install --break-system-packages -q yt-dlp numpy groq httpx pyyaml python-dotenv
