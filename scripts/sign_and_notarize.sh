#!/usr/bin/env bash
set -euo pipefail

# Signs, notarizes, staples, and verifies architecture-specific MAX release artifacts.
# Required environment variables (never hardcoded):
#   MAX_TARGET_ARCH="x86_64" | "arm64"   (defaults to host architecture)
#   DEVELOPER_ID_IDENTITY="Developer ID Application: Your Name (TEAMID)"
#   NOTARY_PROFILE="max-notary-profile"  (stored via `xcrun notarytool store-credentials`)

# Optional environment variables:
#   MAX_OUT_DIR="/path/to/candidate"     (defaults to <repo>/dist-release)

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARCH="${MAX_TARGET_ARCH:-$(uname -m)}"

if [[ "${ARCH}" != "arm64" && "${ARCH}" != "x86_64" ]]; then
  echo "ERROR: Invalid MAX_TARGET_ARCH='${ARCH}'. Expected 'arm64' or 'x86_64'." >&2
  exit 1
fi

OUT_DIR="${MAX_OUT_DIR:-${ROOT_DIR}/dist-release}"
APP_DIR="${OUT_DIR}/MAX-${ARCH}.app"
DMG_PATH="${OUT_DIR}/MAX-${ARCH}.dmg"
ENTITLEMENTS="${ROOT_DIR}/native/macos/max.entitlements"

if [[ -z "${DEVELOPER_ID_IDENTITY:-}" ]]; then
  echo "BLOCKED: DEVELOPER_ID_IDENTITY is not set. Cannot sign MAX-${ARCH}.app." >&2
  exit 2
fi
if [[ -z "${NOTARY_PROFILE:-}" ]]; then
  echo "BLOCKED: NOTARY_PROFILE is not set. Notarization cannot proceed." >&2
  exit 2
fi
if [[ ! -d "${APP_DIR}" ]]; then
  echo "ERROR: ${APP_DIR} not found. Run scripts/build_macos_app.sh with MAX_TARGET_ARCH=${ARCH} first." >&2
  exit 1
fi
if [[ ! -f "${ENTITLEMENTS}" ]]; then
  echo "ERROR: Entitlements file missing at ${ENTITLEMENTS}." >&2
  exit 1
fi

# Guard against accidental development-only entitlements
for forbidden in "com.apple.security.get-task-allow" "com.apple.security.cs.disable-library-validation" "com.apple.security.cs.allow-dyld-environment-variables"; do
  if grep -q "${forbidden}" "${ENTITLEMENTS}"; then
    echo "ERROR: Forbidden development entitlement '${forbidden}' detected in ${ENTITLEMENTS}." >&2
    exit 3
  fi
done

echo "=== Signing nested Mach-O libraries (.dylib / .so) for ${ARCH} ==="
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

echo "=== Signing nested helper, launcher, and outer app bundle ==="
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

echo "=== Verifying application signature & Gatekeeper ==="
codesign --verify --deep --strict --verbose=2 "${APP_DIR}"
spctl --assess --type exec --verbose=2 "${APP_DIR}"

echo "=== Creating and signing DMG (${DMG_PATH}) ==="
rm -f "${DMG_PATH}"
hdiutil create -volname "MAX" -srcfolder "${APP_DIR}" -ov -format UDZO "${DMG_PATH}"
codesign --force --timestamp --sign "${DEVELOPER_ID_IDENTITY}" "${DMG_PATH}"

echo "=== Submitting DMG for Apple notarization ==="
xcrun notarytool submit "${DMG_PATH}" --keychain-profile "${NOTARY_PROFILE}" --wait

echo "=== Stapling and validating notarization ticket ==="
xcrun stapler staple "${DMG_PATH}"
xcrun stapler validate "${DMG_PATH}"
spctl --assess --type open --context context:primary-signature --verbose=2 "${DMG_PATH}"

echo "SUCCESS: MAX-${ARCH}.app and MAX-${ARCH}.dmg signed, notarized, stapled, and verified."
