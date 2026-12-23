#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${ROOT_DIR}/dist-release"
APP_DIR="${OUT_DIR}/MAX.app"
CONTENTS="${APP_DIR}/Contents"
SDK_PATH="/Library/Developer/CommandLineTools/SDKs/MacOSX15.4.sdk"

echo "=== Building MAX.app (unsigned local artifact) ==="
rm -rf "${APP_DIR}"
mkdir -p "${CONTENTS}/MacOS" "${CONTENTS}/Helpers" "${CONTENTS}/Resources/backend" "${CONTENTS}/Resources/frontend"

cp "${ROOT_DIR}/native/macos/Info.plist" "${CONTENTS}/Info.plist"
if [[ -f "${ROOT_DIR}/native/macos/MAX.icns" ]]; then
  cp "${ROOT_DIR}/native/macos/MAX.icns" "${CONTENTS}/Resources/MAX.icns"
fi

# Ensure frontend production build exists
if [[ ! -f "${ROOT_DIR}/frontend/dist/index.html" ]]; then
  npm --prefix "${ROOT_DIR}/frontend" run build
fi
cp -R "${ROOT_DIR}/frontend/dist/" "${CONTENTS}/Resources/frontend/"

# Copy backend code ONLY (never copy secrets, .env, DBs, keys, logs, or secure/)
rsync -a \
  --exclude='.env' \
  --exclude='.env.*' \
  --exclude='*.db' \
  --exclude='*.db-*' \
  --exclude='*.vault_key' \
  --exclude='*.key' \
  --exclude='secure/' \
  --exclude='logs/' \
  --exclude='__pycache__/' \
  --exclude='*.pyc' \
  --exclude='backend/' \
  --exclude='data/owner_*' \
  "${ROOT_DIR}/backend/" "${CONTENTS}/Resources/backend/"

# Compile native Swift launcher & helper using verified MacOSX15.4.sdk
swiftc -sdk "${SDK_PATH}" -O -o "${CONTENTS}/MacOS/MAX" "${ROOT_DIR}/native/macos/MaxLauncher.swift"
swiftc -sdk "${SDK_PATH}" -O -o "${CONTENTS}/Helpers/MaxHost" "${ROOT_DIR}/native/macos/MaxHost.swift"
chmod +x "${CONTENTS}/MacOS/MAX" "${CONTENTS}/Helpers/MaxHost"

echo "Built: ${APP_DIR}"

if [[ "${MAX_BUILD_DMG:-0}" == "1" ]]; then
  DMG_PATH="${OUT_DIR}/MAX-1.0.0-dev.dmg"
  rm -f "${DMG_PATH}"
  hdiutil create -volname "MAX" -srcfolder "${APP_DIR}" -ov -format UDZO "${DMG_PATH}"
  echo "Built DMG: ${DMG_PATH}"
fi
