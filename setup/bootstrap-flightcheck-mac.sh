#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# ESS ADK — macOS Bootstrap (FlightCheck Only)
#
# One-liner entry point:
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-flightcheck-mac.sh)"
# ---------------------------------------------------------------------------
set -euo pipefail

export FLIGHTCHECK_ONLY="true"

# Parse optional --branch / --source-base-url / --ring arguments
BRANCH="main"
ALLOW_CUSTOM_REF="${ESS_ADK_ALLOW_CUSTOM_REF:-false}"
SOURCE_BASE_URL=""
RING_ARG=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --branch)       BRANCH="$2"; shift 2 ;;
        --allow-custom-ref) ALLOW_CUSTOM_REF=true; shift ;;
        --source-base-url) SOURCE_BASE_URL="$2"; shift 2 ;;
        --ring)         RING_ARG="$2"; shift 2 ;;
        *) shift ;;
    esac
done
if [[ "$BRANCH" != "main" && "$ALLOW_CUSTOM_REF" != "true" ]]; then
    echo "ERROR: Testing another branch or tag requires --allow-custom-ref." >&2
    exit 2
fi
export ESS_ADK_ALLOW_CUSTOM_REF="$ALLOW_CUSTOM_REF"
SOURCE_BASE_URL="${SOURCE_BASE_URL:-${ESS_ADK_SOURCE_URL:-https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/$BRANCH/setup}}"
# Forward the ring choice to install-ess-adk.sh via the RING env var. Explicit
# --ring wins over an inherited RING env from the caller so a mistake in the
# shell environment can't silently override the one-liner argument. Validate
# up front so a typo fails fast at the bootstrap step (matches Windows
# `-Ring`'s ValidateSet behavior) instead of exiting mid-install.
if [[ -n "$RING_ARG" ]]; then
    case "$RING_ARG" in
        prod|preprod|test) ;;
        *)
            echo "ERROR: --ring must be prod, preprod, or test (got '$RING_ARG')" >&2
            exit 2
            ;;
    esac
    export RING="$RING_ARG"
fi

TEMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TEMP_DIR"' EXIT

echo "Fetching ESS ADK installer to $TEMP_DIR"
INSTALLER_URL="$SOURCE_BASE_URL/install-ess-adk.sh"
echo "  $INSTALLER_URL"

if ! curl -fsSL "$INSTALLER_URL" -o "$TEMP_DIR/install-ess-adk.sh"; then
    echo "  [ERR] Failed to download: $INSTALLER_URL" >&2
    echo "  If raw.githubusercontent.com is blocked by your firewall/proxy," >&2
    echo "  clone the repo manually and run: FLIGHTCHECK_ONLY=true setup/install-ess-adk.sh" >&2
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

# Run in-memory (source) to avoid any permission issues
export ESS_ADK_BRANCH="$BRANCH"
bash "$TEMP_DIR/install-ess-adk.sh"
