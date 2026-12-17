#!/bin/sh
# Select one explicit provider path; no credentials in arguments or output.
set -eu
case "${VOICE_PROVIDER:-mock}" in
  mock)
    unset DEEPGRAM_API_KEY GEMINI_API_KEY
    exec python services/voice-engine/local_voice_demo.py --worker-only
    ;;
  live)
    : "${DEEPGRAM_API_KEY:?Set the Deepgram secret before selecting live}"
    : "${GEMINI_API_KEY:?Set the Gemini secret before selecting live}"
    if [ -z "${VOICE_BUSINESS_TIMEZONE:-}" ] && [ -z "${VOICE_WORKSPACE_TIMEZONES:-}" ]; then
      echo 'Configure a default or workspace IANA timezone before selecting live.' >&2
      exit 64
    fi
    exec python services/voice-engine/local_voice_demo.py \
      --worker-only --deepgram-stt --gemini-hours --bilingual
    ;;
  *)
    echo 'VOICE_PROVIDER must be mock or live' >&2
    exit 64
    ;;
esac
