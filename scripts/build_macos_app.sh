#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARCH="${MAX_TARGET_ARCH:-$(uname -m)}"
RELEASE_MODE="${MAX_RELEASE_MODE:-0}"

if [[ "${ARCH}" != "arm64" && "${ARCH}" != "x86_64" ]]; then
  echo "ERROR: Invalid MAX_TARGET_ARCH='${ARCH}'. Expected 'arm64' or 'x86_64'." >&2
  exit 1
fi

# Validate release runtime requirement BEFORE modifying any existing app bundle
if [[ -n "${MAX_PYTHON_RUNTIME_DIR:-}" ]]; then
  if [[ ! -x "${MAX_PYTHON_RUNTIME_DIR}/bin/python3" ]]; then
    echo "ERROR: MAX_PYTHON_RUNTIME_DIR/bin/python3 missing or not executable." >&2
    exit 2
  fi
  PY_ARCHS="$(lipo -archs "${MAX_PYTHON_RUNTIME_DIR}/bin/python3")"
  if [[ " ${PY_ARCHS} " != *" ${ARCH} "* ]]; then
    echo "ERROR: Bundled Python arch '${PY_ARCHS}' does not match target '${ARCH}'." >&2
    exit 3
  fi
elif [[ "${RELEASE_MODE}" == "1" ]]; then
  echo "ERROR: MAX_RELEASE_MODE=1 requires a verified relocatable MAX_PYTHON_RUNTIME_DIR for '${ARCH}'." >&2
  exit 4
fi

OUT_DIR="${MAX_OUT_DIR:-${ROOT_DIR}/dist-release}"
APP_DIR="${OUT_DIR}/MAX-${ARCH}.app"
CONTENTS="${APP_DIR}/Contents"
MIN_MACOS="${MAX_MIN_MACOS_VERSION:-14.0}"

# Resolve SDK dynamically (avoid hardcoded developer-machine SDK paths)
if [[ -n "${MAX_MACOS_SDK_PATH:-}" ]]; then
  SDK_PATH="${MAX_MACOS_SDK_PATH}"
else
  SDK_PATH="$(xcrun --show-sdk-path 2>/dev/null || true)"
fi
if [[ -z "${SDK_PATH}" || ! -d "${SDK_PATH}" ]]; then
  echo "ERROR: Could not locate a valid macOS SDK (set MAX_MACOS_SDK_PATH)." >&2
  exit 1
fi

echo "=== Building MAX-${ARCH}.app (release_mode=${RELEASE_MODE}) ==="
rm -rf "${APP_DIR}"
mkdir -p "${CONTENTS}/MacOS" "${CONTENTS}/Helpers" "${CONTENTS}/Resources/backend" "${CONTENTS}/Resources/frontend"

cp "${ROOT_DIR}/native/macos/Info.plist" "${CONTENTS}/Info.plist"
if [[ -f "${ROOT_DIR}/native/macos/MAX.icns" ]]; then
  cp "${ROOT_DIR}/native/macos/MAX.icns" "${CONTENTS}/Resources/MAX.icns"
fi

# Always rebuild fresh frontend production assets unless explicitly opted out for debugging
if [[ "${MAX_SKIP_FRONTEND_BUILD:-0}" != "1" || ! -f "${ROOT_DIR}/frontend/dist/index.html" ]]; then
  npm --prefix "${ROOT_DIR}/frontend" run build
fi
if [[ ! -f "${ROOT_DIR}/frontend/dist/index.html" ]]; then
  echo "ERROR: frontend/dist/index.html missing after build." >&2
  exit 1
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

# Bundle verified relocatable Python runtime when supplied via MAX_PYTHON_RUNTIME_DIR
# Never copy the developer's system /Library/Frameworks/Python.framework.
if [[ -n "${MAX_PYTHON_RUNTIME_DIR:-}" ]]; then
  mkdir -p "${CONTENTS}/Resources/python"
  rsync -a --exclude='__pycache__/' --exclude='*.pyc' "${MAX_PYTHON_RUNTIME_DIR}/" "${CONTENTS}/Resources/python/"
  chmod -R go-w "${CONTENTS}/Resources/python"

  # Audit bundled native extensions for target arch and external non-system paths
  python3 - "${CONTENTS}/Resources/python/lib" "${ARCH}" <<'PYEOF'
import pathlib, subprocess, sys
root = pathlib.Path(sys.argv[1])
arch = sys.argv[2]
bad_arch, bad_ref = [], []
for ext in list(root.rglob("*.so")) + list(root.rglob("*.dylib")):
    a = subprocess.run(["lipo", "-archs", str(ext)], capture_output=True, text=True).stdout.strip().split()
    if a and arch not in a:
        bad_arch.append((str(ext), a))
    o = subprocess.run(["otool", "-L", str(ext)], capture_output=True, text=True).stdout
    for ln in o.splitlines()[1:]:
        dep = ln.strip().split(" (")[0]
        if any(dep.startswith(p) for p in ("/usr/local/", "/opt/homebrew/", "/Users/", "/Library/Frameworks/Python")):
            bad_ref.append((str(ext), dep))
if bad_arch or bad_ref:
    print(f"ERROR: native audit failed: bad_arch={bad_arch[:5]} bad_ref={bad_ref[:5]}", file=sys.stderr)
    sys.exit(6)
print(f"Native extension audit passed for arch={arch}.")
PYEOF
else
  echo "NOTE: MAX_PYTHON_RUNTIME_DIR not set; building dev artifact without bundled Python runtime."
fi

# Compile native Swift launcher & helper targeting the exact arch & deployment target
SWIFT_TARGET="${ARCH}-apple-macosx${MIN_MACOS}"
swiftc -sdk "${SDK_PATH}" -target "${SWIFT_TARGET}" -O -o "${CONTENTS}/MacOS/MAX" "${ROOT_DIR}/native/macos/MaxLauncher.swift"
swiftc -sdk "${SDK_PATH}" -target "${SWIFT_TARGET}" -O -o "${CONTENTS}/Helpers/MaxHost" "${ROOT_DIR}/native/macos/MaxHost.swift"
chmod +x "${CONTENTS}/MacOS/MAX" "${CONTENTS}/Helpers/MaxHost"

# Verify compiled binary architectures and minos match target
for bin in "${CONTENTS}/MacOS/MAX" "${CONTENTS}/Helpers/MaxHost"; do
  BIN_ARCHS="$(lipo -archs "${bin}")"
  if [[ "${BIN_ARCHS}" != "${ARCH}" ]]; then
    echo "ERROR: Binary ${bin} has arch '${BIN_ARCHS}', expected '${ARCH}'." >&2
    exit 5
  fi
done

echo "Built: ${APP_DIR} (arch=${ARCH})"

if [[ "${MAX_BUILD_DMG:-0}" == "1" ]]; then
  DMG_PATH="${OUT_DIR}/MAX-${ARCH}.dmg"
  rm -f "${DMG_PATH}"
  hdiutil create -volname "MAX" -srcfolder "${APP_DIR}" -ov -format UDZO "${DMG_PATH}"
  echo "Built DMG: ${DMG_PATH}"
fi
