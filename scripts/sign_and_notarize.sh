#!/usr/bin/env bash
set -euo pipefail

# Signs, notarizes, and staples MAX.app and MAX-1.0.0-dev.dmg.
# Requires environment variables (never hardcoded):
#   DEVELOPER_ID_IDENTITY="Developer ID Application: Your Name (TEAMID)"
#   NOTARY_PROFILE="max-notary-profile"  (stored via `xcrun notarytool store-credentials`)

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="${ROOT_DIR}/dist-release/MAX.app"
DMG_PATH="${ROOT_DIR}/dist-release/MAX-1.0.0-dev.dmg"
ENTITLEMENTS="${ROOT_DIR}/native/macos/max.entitlements"

if [[ -z "${DEVELOPER_ID_IDENTITY:-}" ]]; then
  echo "ERROR: DEVELOPER_ID_IDENTITY is not set." >&2
  exit 1
fi
if [[ ! -d "${APP_DIR}" ]]; then
  echo "ERROR: ${APP_DIR} not found. Run scripts/build_macos_app.sh first." >&2
  exit 1
fi

echo "=== Signing nested Mach-O libraries (.dylib / .so) ==="
if [[ -d "${APP_DIR}/Contents/Resources/python" ]]; then
  while IFS= read -r -d '' lib; do
    codesign --force --options runtime --timestamp --sign "${DEVELOPER_ID_IDENTITY}" "${lib}"
  done < <(find "${APP_DIR}/Contents/Resources/python" -type f \( -name "*.dylib" -o -name "*.so" \) -print0)
  if [[ -x "${APP_DIR}/Contents/Resources/python/bin/python3" ]]; then
    codesign --force --options runtime --timestamp \
      --entitlements "${ENTITLEMENTS}" \
      --sign "${DEVELOPER_ID_IDENTITY}" \
      "${APP_DIR}/Contents/Resources/python/bin/python3"
  fi
fi

echo "=== Signing nested helper and launcher ==="
codesign --force --options runtime --timestamp \
  --entitlements "${ENTITLEMENTS}" \
  --sign "${DEVELOPER_ID_IDENTITY}" \
  "${APP_DIR}/Contents/Helpers/MaxHost"

codesign --force --options runtime --timestamp \
  --entitlements "${ENTITLEMENTS}" \
  --sign "${DEVELOPER_ID_IDENTITY}" \
  "${APP_DIR}/Contents/MacOS/MAX"

codesign --force --options runtime --timestamp \
  --entitlements "${ENTITLEMENTS}" \
  --sign "${DEVELOPER_ID_IDENTITY}" \
  "${APP_DIR}"

echo "=== Verifying signatures ==="
codesign --verify --deep --strict --verbose=2 "${APP_DIR}"

echo "=== Creating and signing DMG ==="
rm -f "${DMG_PATH}"
hdiutil create -volname "MAX" -srcfolder "${APP_DIR}" -ov -format UDZO "${DMG_PATH}"
codesign --force --timestamp --sign "${DEVELOPER_ID_IDENTITY}" "${DMG_PATH}"

if [[ -n "${NOTARY_PROFILE:-}" ]]; then
  echo "=== Submitting for notarization ==="
  xcrun notarytool submit "${DMG_PATH}" --keychain-profile "${NOTARY_PROFILE}" --wait
  xcrun stapler staple "${DMG_PATH}"
  spctl --assess --type open --context context:primary-signature --verbose "${DMG_PATH}"
else
  echo "NOTE: NOTARY_PROFILE not set; skipping notarization and stapling."
fi
