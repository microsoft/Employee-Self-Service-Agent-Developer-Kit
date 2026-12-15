#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# ESS ADK - macOS Bootstrap (Maker Mode - formerly "Lite Mode")
#
# One-liner entry point (kept as-is for URL back-compat):
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-lite-mac.sh)"
#
# Installs the full maker kit with the ESS Maker Profile extension enabled,
# giving users the guided rail experience (Maker mode). This is the
# macOS equivalent of the Windows bootstrap-lite.ps1 compat shim: same
# unified install-ess-adk.sh script, mode pinned to 'maker' up front.
# ---------------------------------------------------------------------------
set -euo pipefail

# Maker mode: pin INSTALL_MODE so install-ess-adk.sh skips the mode-prompt
# path and lands the maker in the guided rail layout. Legacy telemetry
# gating: the bash emitter still guards out ESS_TEL_INSTALLER=lite until
# macOS consolidation ships, so we opt this shim out of the new 'adk'
# installer identity by exporting the override.
export INSTALL_MODE="maker"
export ESS_TEL_INSTALLER_OVERRIDE="lite"

# Parse optional --branch / --source-base-url arguments
BRANCH="main"
ALLOW_CUSTOM_REF="${ESS_ADK_ALLOW_CUSTOM_REF:-false}"
SOURCE_BASE_URL=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --branch)       BRANCH="$2"; shift 2 ;;
        --allow-custom-ref) ALLOW_CUSTOM_REF=true; shift ;;
        --source-base-url) SOURCE_BASE_URL="$2"; shift 2 ;;
        *) shift ;;
    esac
done
if [[ "$BRANCH" != "main" && "$ALLOW_CUSTOM_REF" != "true" ]]; then
    echo "ERROR: Testing another branch or tag requires --allow-custom-ref." >&2
    exit 2
fi
export ESS_ADK_ALLOW_CUSTOM_REF="$ALLOW_CUSTOM_REF"
SOURCE_BASE_URL="${SOURCE_BASE_URL:-${ESS_ADK_SOURCE_URL:-https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/$BRANCH/setup}}"

TEMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TEMP_DIR"' EXIT

echo "Fetching ESS ADK installer to $TEMP_DIR"
INSTALLER_URL="$SOURCE_BASE_URL/install-ess-adk.sh"
echo "  $INSTALLER_URL"

if ! curl -fsSL "$INSTALLER_URL" -o "$TEMP_DIR/install-ess-adk.sh"; then
    echo "  [ERR] Failed to download: $INSTALLER_URL" >&2
    echo "  If raw.githubusercontent.com is blocked by your firewall/proxy," >&2
    echo "  clone the repo manually and run: setup/install-ess-adk.sh" >&2
    exit 1
fi

# Verify the downloaded file looks like a valid script
if [[ ! -s "$TEMP_DIR/install-ess-adk.sh" ]] || ! head -1 "$TEMP_DIR/install-ess-adk.sh" | grep -q '^#!/'; then
    echo "  [ERR] Downloaded file appears invalid (empty or not a shell script)" >&2
    echo "  A corporate proxy may be intercepting the request." >&2
    exit 1
fi

# Best-effort: fetch the installer telemetry emitter (fail-open — a telemetry
# download failure must never block the install).
if curl -fsSL "$SOURCE_BASE_URL/telemetry/install-telemetry.sh" -o "$TEMP_DIR/install-telemetry.sh" 2>/dev/null; then
    export ESS_INSTALL_TELEMETRY_LIB="$TEMP_DIR/install-telemetry.sh"
fi

# Run the downloaded installer in a subshell to avoid issues if it calls exit
export ESS_ADK_BRANCH="$BRANCH"
bash "$TEMP_DIR/install-ess-adk.sh"
