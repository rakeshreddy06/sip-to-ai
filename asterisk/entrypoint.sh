#!/bin/sh
set -eu

EXTERNAL_IP="${ASTERISK_EXTERNAL_IP:-10.0.0.155}"
PJSIP_CONF="/etc/asterisk/pjsip.conf"

if [ -f "$PJSIP_CONF" ]; then
    sed -i \
        -e "s|^external_media_address=.*|external_media_address=${EXTERNAL_IP}|" \
        -e "s|^external_signaling_address=.*|external_signaling_address=${EXTERNAL_IP}|" \
        "$PJSIP_CONF"
fi

exec "$@"
