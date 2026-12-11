#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP_BUNDLE="${HOME}/Applications/Declutter.app"
BIN_DIR="${PROJECT_ROOT}/bin"
CLI_WRAPPER="${HOME}/.local/bin/declutter"

mkdir -p "${BIN_DIR}"
mkdir -p "${APP_BUNDLE}/Contents/MacOS"
mkdir -p "${APP_BUNDLE}/Contents/Resources/app"

echo "1/5 Compiling native Swift Trash helper (declutter-trash)..."
swiftc -O "${PROJECT_ROOT}/macos/declutter-trash.swift" -o "${BIN_DIR}/declutter-trash"
cp "${BIN_DIR}/declutter-trash" "${APP_BUNDLE}/Contents/MacOS/declutter-trash"

echo "2/5 Compiling native macOS app (Declutter.app)..."
swiftc -O \
  -framework AppKit \
  -framework WebKit \
  -framework Foundation \
  "${PROJECT_ROOT}/macos/DeclutterApp.swift" \
  -o "${APP_BUNDLE}/Contents/MacOS/Declutter"

echo "3/5 Generating AppIcon.icns and bundling app sources..."
swift "${PROJECT_ROOT}/macos/make_icon.swift" "${APP_BUNDLE}/Contents/Resources/AppIcon.icns"
rm -rf "${APP_BUNDLE}/Contents/Resources/app/declutter"
python3 - "${PROJECT_ROOT}/declutter" "${APP_BUNDLE}/Contents/Resources/app/declutter" <<'PY'
import shutil, sys
from pathlib import Path
shutil.copytree(Path(sys.argv[1]), Path(sys.argv[2]), ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
PY

echo "4/5 Writing Info.plist and ad-hoc signing Declutter.app..."
cat > "${APP_BUNDLE}/Contents/Info.plist" << 'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleExecutable</key>
    <string>Declutter</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>CFBundleIdentifier</key>
    <string>io.iznawtthere.declutter</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>Declutter Pro</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>2.0.0</string>
    <key>CFBundleVersion</key>
    <string>2.0.0</string>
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
    <string>Declutter scans and organizes screenshots, recordings, and files on your Desktop.</string>
    <key>NSDownloadsFolderUsageDescription</key>
    <string>Declutter classifies downloads, removes old installers and exact duplicates safely to Trash.</string>
    <key>NSDocumentsFolderUsageDescription</key>
    <string>Declutter can organize user-configured folders in Documents.</string>
</dict>
</plist>
PLIST

codesign --force --deep --sign - "${APP_BUNDLE}"

echo "5/5 Installing CLI wrapper at ${CLI_WRAPPER}..."
mkdir -p "$(dirname "${CLI_WRAPPER}")"
cat > "${CLI_WRAPPER}" << 'WRAPPER'
#!/usr/bin/env bash
export PYTHONPATH="${PROJECT_ROOT}\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m declutter "\$@"
WRAPPER
chmod +x "${CLI_WRAPPER}"

echo "✓ Build complete:"
echo "  App: ${APP_BUNDLE}"
echo "  CLI: ${CLI_WRAPPER}"
