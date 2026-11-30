#!/usr/bin/env bash
#
# Build, sign, notarise and package the SessionKeys Mac app.
#
#   scripts/release-macos.sh 0.1.0                    build dist/SessionKeys-0.1.0-universal.dmg
#   scripts/release-macos.sh 0.1.0 --publish-github   ... and publish it as GitHub release 0.1.0
#
# Needs a "Developer ID Application" certificate for the team below in the
# login keychain, an App Store Connect API key in .env (see .env.template),
# and create-dmg (npm install --global create-dmg).

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${1:-}"
PUBLISH_GITHUB=false
TEAM_ID="52RD2GH5DP"
GITHUB_REPO="DJBen/SessionKeys"

if [[ "$VERSION" == "" ]]; then
    echo "Usage: $0 <major.minor.patch> [--publish-github]" >&2
    exit 1
fi
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Error: version must use major.minor.patch, for example 0.1.0" >&2
    exit 1
fi
shift
while [[ $# -gt 0 ]]; do
    case "$1" in
        --publish-github) PUBLISH_GITHUB=true ;;
        *) echo "Error: unknown option: $1" >&2; exit 1 ;;
    esac
    shift
done

if [[ -f "$REPO_ROOT/.env" ]]; then
    set -a
    # shellcheck disable=SC1091
    source "$REPO_ROOT/.env"
    set +a
fi

for tool in xcodebuild xcrun security codesign spctl lipo shasum create-dmg; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Error: required tool is missing: $tool" >&2
        [[ "$tool" == "create-dmg" ]] && echo "Install it with: npm install --global create-dmg" >&2
        exit 1
    fi
done

DEVELOPER_ID_IDENTITY="$(security find-identity -v -p codesigning | awk -v team="($TEAM_ID)" '/Developer ID Application:/ && index($0, team) {print $2; exit}')"
if [[ -z "$DEVELOPER_ID_IDENTITY" ]]; then
    echo "Error: no Developer ID Application certificate for team $TEAM_ID is in the login keychain." >&2
    exit 1
fi

BUILD_DIR="$(mktemp -d)"
cleanup() { rm -rf "$BUILD_DIR"; }
trap cleanup EXIT

ASC_KEY_ID="${ASC_KEY_ID:-}"
ASC_ISSUER_ID="${ASC_ISSUER_ID:-}"
ASC_KEY_PATH="${ASC_KEY_PATH:-}"
ASC_PRIVATE_KEY_BASE64="${ASC_PRIVATE_KEY_BASE64:-}"
if [[ -z "$ASC_KEY_ID" || -z "$ASC_ISSUER_ID" ]]; then
    echo "Error: ASC_KEY_ID and ASC_ISSUER_ID must be set in the environment or .env." >&2
    exit 1
fi
if [[ -n "$ASC_PRIVATE_KEY_BASE64" ]]; then
    KEY_DIRECTORY="$BUILD_DIR/private_keys"
    ASC_KEY_PATH="$KEY_DIRECTORY/AuthKey_${ASC_KEY_ID}.p8"
    mkdir -p "$KEY_DIRECTORY"
    chmod 700 "$KEY_DIRECTORY"
    if ! printf '%s' "$ASC_PRIVATE_KEY_BASE64" | /usr/bin/base64 -D >"$ASC_KEY_PATH"; then
        echo "Error: ASC_PRIVATE_KEY_BASE64 is not valid base64." >&2
        exit 1
    fi
    chmod 600 "$ASC_KEY_PATH"
elif [[ -z "$ASC_KEY_PATH" ]]; then
    ASC_KEY_PATH="$HOME/.appstoreconnect/private_keys/AuthKey_${ASC_KEY_ID}.p8"
fi
if [[ ! -f "$ASC_KEY_PATH" ]] || ! grep -q -- '-----BEGIN PRIVATE KEY-----' "$ASC_KEY_PATH"; then
    echo "Error: a valid App Store Connect .p8 private key was not provided." >&2
    echo "Set ASC_PRIVATE_KEY_BASE64 or ASC_KEY_PATH in .env." >&2
    exit 1
fi

NOTES_PATH="$REPO_ROOT/mac/ReleaseNotes/$VERSION.md"
if $PUBLISH_GITHUB; then
    if ! command -v gh >/dev/null 2>&1 || ! gh auth status >/dev/null 2>&1; then
        echo "Error: gh must be installed and signed in to use --publish-github" >&2
        exit 1
    fi
    if [[ -n "$(git -C "$REPO_ROOT" status --porcelain)" ]]; then
        echo "Error: commit all release source changes before publishing to GitHub." >&2
        exit 1
    fi
    if [[ ! -f "$NOTES_PATH" ]]; then
        echo "Error: write the release notes first: $NOTES_PATH" >&2
        exit 1
    fi
fi

PROJECT="$REPO_ROOT/mac/SessionKeys.xcodeproj"
SCHEME="SessionKeys"
BUILD_NUMBER="$(date -u +%Y%m%d%H%M)"
TAG="$VERSION"
DIST_DIR="$REPO_ROOT/dist"
DMG_NAME="SessionKeys-${VERSION}-universal.dmg"
DMG_PATH="$DIST_DIR/$DMG_NAME"
CHECKSUM_PATH="$DMG_PATH.sha256"
ARCHIVE_PATH="$BUILD_DIR/SessionKeys.xcarchive"
NOTARY_RESULT="$BUILD_DIR/notary-result.json"
APPCAST_PATH="$DIST_DIR/appcast.xml"

mkdir -p "$DIST_DIR"
if [[ -e "$DMG_PATH" || -e "$CHECKSUM_PATH" ]]; then
    echo "Error: release output already exists for $VERSION in $DIST_DIR" >&2
    exit 1
fi

# The app has no entitlements that need a provisioning profile, so the
# archive is signed with the Developer ID certificate directly.
echo "Building SessionKeys $VERSION ($BUILD_NUMBER) for arm64 and x86_64..."
xcodebuild archive \
    -project "$PROJECT" \
    -scheme "$SCHEME" \
    -configuration Release \
    -destination 'generic/platform=macOS' \
    -archivePath "$ARCHIVE_PATH" \
    -derivedDataPath "$BUILD_DIR/derived" \
    CODE_SIGN_STYLE=Manual \
    CODE_SIGN_IDENTITY="Developer ID Application" \
    DEVELOPMENT_TEAM="$TEAM_ID" \
    PROVISIONING_PROFILE_SPECIFIER= \
    CODE_SIGN_INJECT_BASE_ENTITLEMENTS=NO \
    OTHER_CODE_SIGN_FLAGS="--timestamp" \
    MARKETING_VERSION="$VERSION" \
    CURRENT_PROJECT_VERSION="$BUILD_NUMBER" \
    ARCHS='arm64 x86_64' \
    ONLY_ACTIVE_ARCH=NO \
    | grep -E "error|warning: .*sign|ARCHIVE" || true

APP_PATH="$ARCHIVE_PATH/Products/Applications/SessionKeys.app"
if [[ ! -d "$APP_PATH" ]]; then
    echo "Error: the archive holds no SessionKeys.app" >&2
    exit 1
fi

ARCHITECTURES="$(lipo -archs "$APP_PATH/Contents/MacOS/SessionKeys")"
if [[ " $ARCHITECTURES " != *" arm64 "* || " $ARCHITECTURES " != *" x86_64 "* ]]; then
    echo "Error: expected a universal binary, found: $ARCHITECTURES" >&2
    exit 1
fi
BUILT_VERSION="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$APP_PATH/Contents/Info.plist")"
if [[ "$BUILT_VERSION" != "$VERSION" ]]; then
    echo "Error: the app reports version $BUILT_VERSION, expected $VERSION" >&2
    exit 1
fi

# Sparkle (the updater) arrives with helper programs inside it that are not
# signed by us. Apple's notary refuses those, so each is signed again with
# the Developer ID, from the inside out, and then the app around them.
SPARKLE="$APP_PATH/Contents/Frameworks/Sparkle.framework"
if [[ ! -d "$SPARKLE" ]]; then
    echo "Error: the app holds no Sparkle.framework" >&2
    exit 1
fi
resign() { codesign --force --sign "$DEVELOPER_ID_IDENTITY" --options runtime --timestamp "$@"; }
resign "$SPARKLE/Versions/B/XPCServices/Installer.xpc"
resign --preserve-metadata=entitlements "$SPARKLE/Versions/B/XPCServices/Downloader.xpc"
resign "$SPARKLE/Versions/B/Autoupdate"
resign "$SPARKLE/Versions/B/Updater.app"
resign "$SPARKLE"
resign --preserve-metadata=identifier,entitlements,requirements,flags "$APP_PATH"

codesign --verify --deep --strict --verbose=2 "$APP_PATH"
codesign --verify --strict \
    -R "=anchor apple generic and certificate leaf[subject.OU] = \"$TEAM_ID\" and identifier \"com.sessionkeys.SessionKeys\"" \
    "$APP_PATH"
if codesign -d --entitlements - "$APP_PATH" 2>/dev/null | grep -q "get-task-allow"; then
    echo "Error: the app is signed for debugging (get-task-allow)" >&2
    exit 1
fi

"$REPO_ROOT/scripts/make-dmg.sh" "$APP_PATH" "$DMG_PATH" "$DEVELOPER_ID_IDENTITY"

echo "Submitting the DMG to Apple's notary service..."
set +e
xcrun notarytool submit "$DMG_PATH" \
    --key "$ASC_KEY_PATH" --key-id "$ASC_KEY_ID" --issuer "$ASC_ISSUER_ID" \
    --wait --output-format json >"$NOTARY_RESULT"
NOTARY_EXIT=$?
set -e
SUBMISSION_ID="$(plutil -extract id raw "$NOTARY_RESULT" 2>/dev/null || true)"
NOTARY_STATUS="$(plutil -extract status raw "$NOTARY_RESULT" 2>/dev/null || true)"
echo "Notary: ${NOTARY_STATUS:-no answer} (${SUBMISSION_ID:-no id})"
if [[ $NOTARY_EXIT -ne 0 || "$NOTARY_STATUS" != "Accepted" ]]; then
    if [[ -n "$SUBMISSION_ID" ]]; then
        xcrun notarytool log "$SUBMISSION_ID" \
            --key "$ASC_KEY_PATH" --key-id "$ASC_KEY_ID" --issuer "$ASC_ISSUER_ID" || true
    fi
    rm -f "$DMG_PATH"
    echo "Error: notarization was not accepted" >&2
    exit 1
fi

xcrun stapler staple "$DMG_PATH"
xcrun stapler validate "$DMG_PATH"
spctl --assess --verbose=2 --type open --context context:primary-signature "$DMG_PATH"

SHA256="$(shasum -a 256 "$DMG_PATH" | awk '{print $1}')"
printf '%s  %s\n' "$SHA256" "$DMG_NAME" >"$CHECKSUM_PATH"

# The update feed. Installed copies read appcast.xml from the newest GitHub
# release and only accept a download whose signature matches the public key
# in the app (SUPublicEDKey). The private key is in this Mac's login
# Keychain (Sparkle's default "ed25519" entry), or in SPARKLE_SIGNING_KEY.
# This is done after stapling, because stapling changes the file.
SIGN_UPDATE="$BUILD_DIR/derived/SourcePackages/artifacts/sparkle/Sparkle/bin/sign_update"
if [[ ! -x "$SIGN_UPDATE" ]]; then
    echo "Error: Sparkle's sign_update tool was not found at $SIGN_UPDATE" >&2
    exit 1
fi
if [[ -n "${SPARKLE_SIGNING_KEY:-}" ]]; then
    SPARKLE_KEY_FILE="$BUILD_DIR/sparkle_ed25519"
    printf '%s' "$SPARKLE_SIGNING_KEY" >"$SPARKLE_KEY_FILE"
    chmod 600 "$SPARKLE_KEY_FILE"
    SPARKLE_SIGNATURE="$("$SIGN_UPDATE" --ed-key-file "$SPARKLE_KEY_FILE" "$DMG_PATH")"
    rm -f "$SPARKLE_KEY_FILE"
else
    SPARKLE_SIGNATURE="$("$SIGN_UPDATE" "$DMG_PATH")"
fi
ED_SIGNATURE="$(sed -n 's/.*sparkle:edSignature="\([^"]*\)".*/\1/p' <<<"$SPARKLE_SIGNATURE")"
ED_LENGTH="$(sed -n 's/.*length="\([^"]*\)".*/\1/p' <<<"$SPARKLE_SIGNATURE")"
if [[ -z "$ED_SIGNATURE" || -z "$ED_LENGTH" ]]; then
    echo "Error: Sparkle did not return a valid update signature." >&2
    exit 1
fi
MINIMUM_SYSTEM="$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' "$APP_PATH/Contents/Info.plist" 2>/dev/null || echo 26.0)"
cat >"$APPCAST_PATH" <<APPCAST_EOF
<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
  <channel>
    <title>SessionKeys Updates</title>
    <language>en</language>
    <item>
      <title>SessionKeys ${VERSION}</title>
      <pubDate>$(date -R)</pubDate>
      <sparkle:version>${BUILD_NUMBER}</sparkle:version>
      <sparkle:shortVersionString>${VERSION}</sparkle:shortVersionString>
      <sparkle:minimumSystemVersion>${MINIMUM_SYSTEM}</sparkle:minimumSystemVersion>
      <enclosure url="https://github.com/${GITHUB_REPO}/releases/download/${TAG}/${DMG_NAME}"
                 type="application/octet-stream"
                 sparkle:edSignature="${ED_SIGNATURE}"
                 length="${ED_LENGTH}" />
    </item>
  </channel>
</rss>
APPCAST_EOF

if $PUBLISH_GITHUB; then
    cd "$REPO_ROOT"
    if gh release view "$TAG" --repo "$GITHUB_REPO" >/dev/null 2>&1; then
        echo "Error: GitHub release $TAG already exists" >&2
        exit 1
    fi
    if ! git show-ref --verify --quiet "refs/tags/$TAG"; then
        git tag -a "$TAG" -m "SessionKeys $VERSION"
    fi
    if [[ "$(git rev-list -n 1 "$TAG")" != "$(git rev-parse HEAD)" ]]; then
        echo "Error: tag $TAG does not point at this checkout." >&2
        exit 1
    fi
    git push origin "refs/tags/$TAG"
    gh release create "$TAG" --repo "$GITHUB_REPO" --verify-tag \
        --title "SessionKeys $VERSION" --notes-file "$NOTES_PATH" \
        "$DMG_PATH" "$CHECKSUM_PATH" "$APPCAST_PATH"
fi

echo "Release complete:"
echo "  DMG: $DMG_PATH"
echo "  SHA-256: $SHA256"
if ! $PUBLISH_GITHUB; then
    echo "  GitHub publishing was skipped. Re-run with --publish-github when ready."
fi
