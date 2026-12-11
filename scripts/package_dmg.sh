#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

APP_NAME="Declutter Pro"
BUNDLE_ID="com.declutterpro.app"
VERSION="$(python3 -c "import tomllib; print(tomllib.load(open('${PROJECT_ROOT}/pyproject.toml','rb'))['project']['version'])")"
OUTPUT_DIR="${PROJECT_ROOT}/dist"
SIGNING_IDENTITY="${APPLE_SIGNING_IDENTITY:-}"
NOTARY_PROFILE="${APPLE_NOTARY_PROFILE:-}"
ALLOW_ADHOC="0"
DO_NOTARIZE="0"
DO_UNIVERSAL="0"
SKIP_DMG="0"

usage() {
  cat <<'EOF'
Usage: package_dmg.sh [options]

Builds a standalone macOS .app bundle (including bundled Python package) and packages a .dmg.

Options:
  --output-dir <path>    Output directory (default: ./dist)
  --version <ver>        Version string (default: from pyproject.toml)
  --app-name <name>      App bundle display name (default: "Declutter Pro")
  --bundle-id <id>       CFBundleIdentifier (default: "com.declutterpro.app")
  --identity <name>      Developer ID Application signing identity (or $APPLE_SIGNING_IDENTITY)
  --allow-adhoc          Allow ad-hoc signing (-) for local testing without a Developer ID cert
  --notarize             Submit .dmg to Apple Notary service and staple (.app + .dmg)
  --notary-profile <p>   notarytool keychain profile name (or $APPLE_NOTARY_PROFILE)
  --universal            Compile arm64 + x86_64 universal binaries using lipo
  --skip-dmg             Build and sign .app only without creating a .dmg
  -h, --help             Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --output-dir) OUTPUT_DIR="$2"; shift 2 ;;
    --version) VERSION="$2"; shift 2 ;;
    --app-name) APP_NAME="$2"; shift 2 ;;
    --bundle-id) BUNDLE_ID="$2"; shift 2 ;;
    --identity) SIGNING_IDENTITY="$2"; shift 2 ;;
    --allow-adhoc) ALLOW_ADHOC="1"; shift ;;
    --notarize) DO_NOTARIZE="1"; shift ;;
    --notary-profile) NOTARY_PROFILE="$2"; shift 2 ;;
    --universal) DO_UNIVERSAL="1"; shift ;;
    --skip-dmg) SKIP_DMG="1"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

if [[ -z "${SIGNING_IDENTITY}" ]]; then
  if [[ "${ALLOW_ADHOC}" == "1" ]]; then
    SIGNING_IDENTITY="-"
  else
    echo "Error: No signing identity supplied. Pass --identity 'Developer ID Application: ...' (or --allow-adhoc for local testing)." >&2
    exit 1
  fi
fi

if [[ "${DO_NOTARIZE}" == "1" && "${SIGNING_IDENTITY}" == "-" ]]; then
  echo "Error: Notarization requires a real Developer ID Application signing identity (cannot notarize ad-hoc build)." >&2
  exit 1
fi

ARCH_LABEL="$(uname -m)"
if [[ "${DO_UNIVERSAL}" == "1" ]]; then
  ARCH_LABEL="universal"
fi

SLUG_NAME="$(echo "${APP_NAME}" | tr ' ' '-')"
BUILD_TMP="$(mktemp -d)"
trap 'rm -rf "${BUILD_TMP}"' EXIT

APP_BUNDLE="${OUTPUT_DIR}/${APP_NAME}.app"
STAGING_DIR="${BUILD_TMP}/dmg-staging"
DMG_PATH="${OUTPUT_DIR}/${SLUG_NAME}-${VERSION}-${ARCH_LABEL}.dmg"

mkdir -p "${OUTPUT_DIR}"
rm -rf "${APP_BUNDLE}"
mkdir -p "${APP_BUNDLE}/Contents/MacOS" "${APP_BUNDLE}/Contents/Resources/app"

compile_swift_bin() {
  local src="$1"
  local out="$2"
  shift 2
  if [[ "${DO_UNIVERSAL}" == "1" ]]; then
    local arm_bin="${BUILD_TMP}/$(basename "${out}").arm64"
    local x86_bin="${BUILD_TMP}/$(basename "${out}").x86_64"
    swiftc -O -target arm64-apple-macos14.0 "$@" "${src}" -o "${arm_bin}"
    swiftc -O -target x86_64-apple-macos14.0 "$@" "${src}" -o "${x86_bin}"
    lipo -create "${arm_bin}" "${x86_bin}" -output "${out}"
  else
    swiftc -O "$@" "${src}" -o "${out}"
  fi
}

echo "1/6 Compiling native Trash helper (declutter-trash)..."
compile_swift_bin "${PROJECT_ROOT}/macos/declutter-trash.swift" "${APP_BUNDLE}/Contents/MacOS/declutter-trash"

echo "2/6 Compiling native macOS app (${APP_NAME})..."
compile_swift_bin "${PROJECT_ROOT}/macos/DeclutterApp.swift" "${APP_BUNDLE}/Contents/MacOS/Declutter" \
  -framework AppKit -framework WebKit -framework Foundation

echo "3/6 Generating AppIcon.icns and bundling declutter Python package..."
swift "${PROJECT_ROOT}/macos/make_icon.swift" "${APP_BUNDLE}/Contents/Resources/AppIcon.icns"

# Copy clean Python package (no __pycache__ or tests or user config)
python3 - "${PROJECT_ROOT}/declutter" "${APP_BUNDLE}/Contents/Resources/app/declutter" <<'PY'
import shutil, sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
shutil.copytree(
    src,
    dst,
    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
)
PY

cat > "${APP_BUNDLE}/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleDisplayName</key>
    <string>${APP_NAME}</string>
    <key>CFBundleExecutable</key>
    <string>Declutter</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>CFBundleIdentifier</key>
    <string>${BUNDLE_ID}</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>${APP_NAME}</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>${VERSION}</string>
    <key>CFBundleVersion</key>
    <string>${VERSION}</string>
    <key>LSApplicationCategoryType</key>
    <string>public.app-category.utilities</string>
    <key>LSMinimumSystemVersion</key>
    <string>14.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsLocalNetworking</key>
        <true/>
    </dict>
    <key>NSDesktopFolderUsageDescription</key>
    <string>Declutter Pro scans and organizes screenshots, recordings, and files on your Desktop.</string>
    <key>NSDownloadsFolderUsageDescription</key>
    <string>Declutter Pro classifies downloads, removes old installers and exact duplicates safely to Trash.</string>
    <key>NSDocumentsFolderUsageDescription</key>
    <string>Declutter Pro can organize user-configured folders in Documents.</string>
</dict>
</plist>
PLIST

echo "4/6 Code-signing ${APP_BUNDLE}..."
SIGN_ARGS=(--force --deep --sign "${SIGNING_IDENTITY}")
if [[ "${SIGNING_IDENTITY}" != "-" ]]; then
  SIGN_ARGS+=(--options runtime --timestamp --entitlements "${PROJECT_ROOT}/macos/entitlements.plist")
fi

# Sign nested Mach-O helper before signing the outer bundle
codesign "${SIGN_ARGS[@]}" "${APP_BUNDLE}/Contents/MacOS/declutter-trash"
codesign "${SIGN_ARGS[@]}" "${APP_BUNDLE}"
codesign --verify --deep --strict --verbose=2 "${APP_BUNDLE}"

if [[ "${SKIP_DMG}" == "1" ]]; then
  echo "✓ .app build complete: ${APP_BUNDLE}"
  exit 0
fi

echo "5/6 Creating compressed .dmg (${DMG_PATH})..."
mkdir -p "${STAGING_DIR}"
cp -R "${APP_BUNDLE}" "${STAGING_DIR}/${APP_NAME}.app"
ln -s /Applications "${STAGING_DIR}/Applications"
rm -f "${DMG_PATH}" "${DMG_PATH}.sha256"

hdiutil create \
  -volname "${APP_NAME}" \
  -srcfolder "${STAGING_DIR}" \
  -ov \
  -format UDZO \
  -imagekey zlib-level=9 \
  "${DMG_PATH}" >/dev/null

if [[ "${SIGNING_IDENTITY}" != "-" ]]; then
  codesign --force --timestamp --sign "${SIGNING_IDENTITY}" "${DMG_PATH}"
fi
hdiutil verify "${DMG_PATH}" >/dev/null
shasum -a 256 "${DMG_PATH}" > "${DMG_PATH}.sha256"

if [[ "${DO_NOTARIZE}" == "1" ]]; then
  echo "6/6 Submitting ${DMG_PATH} to Apple Notary service and stapling..."
  if [[ -n "${NOTARY_PROFILE}" ]]; then
    xcrun notarytool submit "${DMG_PATH}" --keychain-profile "${NOTARY_PROFILE}" --wait
  elif [[ -n "${APPLE_ID:-}" && -n "${APPLE_TEAM_ID:-}" && -n "${APPLE_APP_PASSWORD:-}" ]]; then
    xcrun notarytool submit "${DMG_PATH}" \
      --apple-id "${APPLE_ID}" \
      --team-id "${APPLE_TEAM_ID}" \
      --password "${APPLE_APP_PASSWORD}" \
      --wait
  else
    echo "Error: Set APPLE_NOTARY_PROFILE (--notary-profile) or APPLE_ID + APPLE_TEAM_ID + APPLE_APP_PASSWORD for notarization." >&2
    exit 1
  fi
  xcrun stapler staple "${APP_BUNDLE}"
  xcrun stapler staple "${DMG_PATH}"
  spctl -a -vvv -t install "${APP_BUNDLE}"
  spctl -a -vvv -t open --context context:primary-signature "${DMG_PATH}"
else
  echo "6/6 Skipped Apple notarization (pass --notarize with Developer ID cert to notarize & staple)."
fi

echo "✓ Packaging complete:"
echo "  App:      ${APP_BUNDLE}"
echo "  DMG:      ${DMG_PATH}"
echo "  Checksum: ${DMG_PATH}.sha256"
