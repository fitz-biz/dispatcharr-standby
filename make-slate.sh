#!/bin/sh
# Render the standby card once, as an MPEG-TS clip that fallbacksrc loops.
# Rendered with GStreamer rather than ffmpeg so the container needs no ffmpeg.
set -e
OUT="${1:-/opt/slate/slate.ts}"
W="${OUT_W:-1280}"
H="${OUT_H:-720}"
TEXT="${SLATE_TEXT:-Standby}"
# Long on purpose: fallbacksrc loops the clip by restarting it, and each restart
# during a stall costs another TIMEOUT_S of silence.
SECONDS_LONG="${SLATE_SECONDS:-600}"
# The pipeline raises this to OUT_FPS; a still card needs no more.
FPS=5

gst-launch-1.0 -q -e \
  videotestsrc pattern=black num-buffers=$((FPS * SECONDS_LONG)) ! \
  "video/x-raw,width=$W,height=$H,framerate=$FPS/1" ! \
  textoverlay text="$TEXT" font-desc="Sans Bold 48" \
    valignment=center halignment=center ! \
  x264enc tune=zerolatency speed-preset=ultrafast key-int-max="$FPS" \
    pass=quant quantizer=20 ! \
  h264parse ! mux. \
  audiotestsrc wave=silence samplesperbuffer=1024 \
    num-buffers=$((48000 * SECONDS_LONG / 1024)) ! \
  "audio/x-raw,rate=48000,channels=2" ! \
  avenc_aac bitrate=32000 ! aacparse ! mux. \
  mpegtsmux name=mux ! filesink location="$OUT"

test -s "$OUT"
