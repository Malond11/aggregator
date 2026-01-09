#!/usr/bin/env bash
# Streamlined AWS Lambda Deployment Script for ATA
# Version: 4.0 (modular, flags, optional auto update)
# Purpose: Build a reproducible Lambda deployment artifact with minimal noise.

set -euo pipefail

###############
# Defaults
###############
ARTIFACT_DIR="dist"                # Parent directory for build + zip
PACKAGE_DIR="lambda_build"         # Staging directory name (inside ARTIFACT_DIR)
ZIP_FILE="ata_lambda.zip"          # Output zip name (inside ARTIFACT_DIR)
FUNCTION_NAME=""                   # Optionally pass --function-name
QUIET=false
SKIP_ZIP=false
AUTO_UPDATE=false                   # If true and FUNCTION_NAME set, push code automatically
INSTALL_DEPS=false                  # If true, vendor dependencies from requirements.txt
VERIFY=true                         # Toggle critical file verification
EXTRA_CRITICAL=()                   # Allow user supplied extra critical paths (always initialized)
SHOW_LAYERS=false                   # Just print recommended layers
ROOT_DIR="$(pwd)"
START_TIME=$(date +%s)

###############
# Colors
###############
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'

log() { $QUIET && return 0; echo -e "$1"; }
die() { echo -e "${RED}Error:${NC} $1" >&2; exit 1; }

usage() {
    cat <<EOF
${CYAN}ATA Lambda Deployment Script${NC}

Usage: ./deploy_ata.sh [options]

Options:
    --function-name NAME    Lambda function to update after build (implies zip)
        --artifact-dir DIR      Parent directory for build + zip (default: $ARTIFACT_DIR)
        --package-dir DIR       Staging directory name inside artifact dir (default: $PACKAGE_DIR)
        --zip-file FILE         Output zip name (default: $ZIP_FILE)
    --quiet                 Suppress non-essential output
    --skip-zip              Build directory only; do not create zip
    --auto-update           After zip, run aws update-function-code (needs aws cli)
    --install-deps          Vendor Python deps from src/requirements.txt into package
    --no-verify             Skip critical file presence verification
    --critical PATH         Add an extra critical path to verify (can repeat)
    --show-layers           Print recommended Lambda layers and exit
        --help                  Show this help

    Auto-pruned file types (excluded from package): *.bak *.sql
    Extend via env var: EXCLUDE_EXTS="bak,sql,md,csv" (comma-separated, no dots).

Environment overrides (alt to flags):
    FUNCTION_NAME, PACKAGE_DIR, ZIP_FILE, QUIET_MODE, AUTO_UPDATE, INSTALL_DEPS

Examples:
    ./deploy_ata.sh --function-name MyAtaFn --auto-update
    QUIET_MODE=true INSTALL_DEPS=true ./deploy_ata.sh
    ./deploy_ata.sh --skip-zip --package-dir build_tmp

Exit codes:
    0 success, 1 generic failure.
EOF
}

###############
# Parse Args
###############
while [[ $# -gt 0 ]]; do
    case "$1" in
        --function-name) FUNCTION_NAME="$2"; shift 2 ;;
        --artifact-dir) ARTIFACT_DIR="$2"; shift 2 ;;
        --package-dir) PACKAGE_DIR="$2"; shift 2 ;;
        --zip-file) ZIP_FILE="$2"; shift 2 ;;
        --quiet) QUIET=true; shift ;;
        --skip-zip) SKIP_ZIP=true; shift ;;
        --auto-update) AUTO_UPDATE=true; shift ;;
        --install-deps) INSTALL_DEPS=true; shift ;;
        --no-verify) VERIFY=false; shift ;;
        --critical) EXTRA_CRITICAL+=("$2"); shift 2 ;;
        --show-layers) SHOW_LAYERS=true; shift ;;
        --help|-h) usage; exit 0 ;;
        *) die "Unknown option: $1" ;;
    esac
done

# Allow env compatibility
if [[ -n "${QUIET_MODE:-}" ]]; then QUIET=$([[ "$QUIET_MODE" == "true" ]] && echo true || echo false); fi
if [[ -n "${AUTO_UPDATE:-}" ]]; then AUTO_UPDATE=$([[ "$AUTO_UPDATE" == "true" ]] && echo true || echo false); fi
if [[ -n "${INSTALL_DEPS:-}" ]]; then INSTALL_DEPS=$([[ "$INSTALL_DEPS" == "true" ]] && echo true || echo false); fi

if $SHOW_LAYERS; then
    echo "Recommended Layers:"; echo "  - AWSSDKPandas-Python312"; echo "  - ConnectToDB"; echo "  - AWSLambdaPowertoolsPythonV3"; exit 0
fi

###############
# Pre-flight Checks
###############
command -v zip >/dev/null 2>&1 || die "zip command not found. Install 'zip' first."
if $INSTALL_DEPS && [[ ! -f src/requirements.txt ]]; then die "--install-deps requested but src/requirements.txt not found"; fi

log "${GREEN}▶ Building ATA Lambda package${NC}"
log "Settings: artifact_dir=${ARTIFACT_DIR}, package_dir=${PACKAGE_DIR}, zip=${ZIP_FILE}, install_deps=${INSTALL_DEPS}, verify=${VERIFY}, auto_update=${AUTO_UPDATE}" || true

mkdir -p "$ARTIFACT_DIR"
rm -rf "$ARTIFACT_DIR/$PACKAGE_DIR" "$ARTIFACT_DIR/$ZIP_FILE" 2>/dev/null || true
mkdir -p "$ARTIFACT_DIR/$PACKAGE_DIR"

###############
# Copy Sources
###############
copy_tree() { local src="$1" dest="$2"; [[ -d "$src" ]] || die "Missing directory: $src"; cp -R "$src" "$dest"; }

copy_tree "src" "$ARTIFACT_DIR/$PACKAGE_DIR/"
mkdir -p "$ARTIFACT_DIR/$PACKAGE_DIR/shared"
copy_tree "shared/ATA" "$ARTIFACT_DIR/$PACKAGE_DIR/shared/"
cp src/app.py "$ARTIFACT_DIR/$PACKAGE_DIR/app.py"  # root handler convenience
echo "# Shared modules" > "$ARTIFACT_DIR/$PACKAGE_DIR/shared/__init__.py"

###############
# Dependencies
###############
if $INSTALL_DEPS; then
    log "${YELLOW}Installing dependencies into package (vendoring)...${NC}"
    # Use a temporary virtual environment path within build
        python3 -m pip install --disable-pip-version-check --no-cache-dir -r src/requirements.txt -t "$ARTIFACT_DIR/$PACKAGE_DIR" || die "pip install failed"
fi

###############
# Cleanup
###############
log "${YELLOW}Removing cache & metadata files...${NC}" || true
find "$ARTIFACT_DIR/$PACKAGE_DIR" -name "*.pyc" -delete 2>/dev/null || true
find "$ARTIFACT_DIR/$PACKAGE_DIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "$ARTIFACT_DIR/$PACKAGE_DIR" -name "*.DS_Store" -delete 2>/dev/null || true
find "$ARTIFACT_DIR/$PACKAGE_DIR" -name ".git" -type d -exec rm -rf {} + 2>/dev/null || true
find "$ARTIFACT_DIR/$PACKAGE_DIR" -name ".gitignore" -delete 2>/dev/null || true

###############
# Prune Unneeded File Types (.bak, .sql + user extensions)
###############
DEFAULT_EXCLUDES=(bak sql)
if [[ -n "${EXCLUDE_EXTS:-}" ]]; then
    IFS=',' read -r -a USER_EXCLUDES <<< "$EXCLUDE_EXTS"
    DEFAULT_EXCLUDES+=("${USER_EXCLUDES[@]}")
fi
for ext in "${DEFAULT_EXCLUDES[@]}"; do
    # Remove matching files quietly
    find "$ARTIFACT_DIR/$PACKAGE_DIR" -type f -name "*.${ext}" -delete 2>/dev/null || true
done

###############
# Build zip exclude patterns array (defensive double exclusion)
###############
ZIP_EXCLUDES=("*.pyc" "*__pycache__*" "*.DS_Store" ".git/*" ".gitignore")
for ext in "${DEFAULT_EXCLUDES[@]}"; do
    ZIP_EXCLUDES+=("*.${ext}")
done

###############
# Verification
###############
CRITICAL_FILES=(
    "app.py"
    "src/app.py"
    "shared/ATA/ata_main_service.py"
    "shared/ATA/business_logic/crashes/metrics_calculator.py"
    "shared/ATA/business_logic/speed_test/metrics_calculator.py"
)
if (( ${#EXTRA_CRITICAL[@]} > 0 )); then
    CRITICAL_FILES+=("${EXTRA_CRITICAL[@]}")
fi

MISSING=()
if $VERIFY; then
    for f in "${CRITICAL_FILES[@]}"; do
        [[ -e "$ARTIFACT_DIR/$PACKAGE_DIR/$f" ]] || MISSING+=("$f")
    done
    if (( ${#MISSING[@]} > 0 )); then
        log "${RED}Missing critical files:${NC}"; for m in "${MISSING[@]}"; do log "  ❌ $m"; done; die "Critical verification failed";
    else
        log "${GREEN}All critical files present.${NC}" || true
    fi
fi

###############
# Metrics
###############
TOTAL_PY=$(find "$ARTIFACT_DIR/$PACKAGE_DIR" -type f -name "*.py" | wc -l | tr -d ' ')
TOTAL_JSON=$(find "$ARTIFACT_DIR/$PACKAGE_DIR" -type f -name "*.json" | wc -l | tr -d ' ')
TOTAL_DIRS=$(find "$ARTIFACT_DIR/$PACKAGE_DIR" -type d | wc -l | tr -d ' ')
log "${CYAN}Stats:${NC} py_files=$TOTAL_PY json_files=$TOTAL_JSON dirs=$TOTAL_DIRS"

###############
# Zip
###############
if ! $SKIP_ZIP; then
    log "${YELLOW}Creating zip archive...${NC}" || true
    (
        cd "$ARTIFACT_DIR/$PACKAGE_DIR" && \
        zip -rq -9 "../$ZIP_FILE" . $(printf ' -x %s' "${ZIP_EXCLUDES[@]}")
    )
    ZIP_SIZE=$(du -h "$ARTIFACT_DIR/$ZIP_FILE" | cut -f1)
    log "${GREEN}✔ Built $ARTIFACT_DIR/$ZIP_FILE ($ZIP_SIZE)${NC}" || true
else
    log "${YELLOW}Skipping zip creation per --skip-zip${NC}" || true
fi

###############
# Optional AWS Update
###############
if $AUTO_UPDATE; then
    [[ -n "$FUNCTION_NAME" ]] || die "--auto-update requires --function-name"
    command -v aws >/dev/null 2>&1 || die "AWS CLI not found for auto update"
    $SKIP_ZIP && die "Cannot auto-update when --skip-zip used"
    log "${YELLOW}Updating Lambda function code: $FUNCTION_NAME ...${NC}" || true
        aws lambda update-function-code --function-name "$FUNCTION_NAME" --zip-file "fileb://$ARTIFACT_DIR/$ZIP_FILE" >/dev/null || die "aws update-function-code failed"
    # Cache bust (ENV variable) to force new load
    BUST="$(date +%Y%m%d-%H%M%S)"
    log "${YELLOW}Applying cache bust environment update...${NC}" || true
    aws lambda update-function-configuration --function-name "$FUNCTION_NAME" --environment "Variables={CACHE_BUST=$BUST}" >/dev/null || die "aws update-function-configuration failed"
    log "${GREEN}Lambda code + cache bust applied.${NC}" || true
fi

###############
# Summary
###############
END_TIME=$(date +%s)
DURATION=$(( END_TIME - START_TIME ))
log "${GREEN}Deployment artifact ready.${NC}" || true
log "${CYAN}Summary:${NC}" || true
log "  Artifact dir: $ARTIFACT_DIR"
log "  Build dir: $ARTIFACT_DIR/$PACKAGE_DIR"
log "  Zip file: $([[ $SKIP_ZIP == true ]] && echo '(skipped)' || echo $ARTIFACT_DIR/$ZIP_FILE)"
log "  Python files: $TOTAL_PY | JSON: $TOTAL_JSON | Dirs: $TOTAL_DIRS"
log "  Duration: ${DURATION}s"
[[ -n "$FUNCTION_NAME" ]] && log "  Target function: $FUNCTION_NAME" || true
if ! $QUIET; then
    echo ""; echo "Next Steps:"; echo "  aws lambda update-function-code --function-name <fn> --zip-file fileb://$ZIP_FILE"; echo "  aws lambda update-function-configuration --function-name <fn> --environment Variables={CACHE_BUST=$(date +%Y%m%d-%H%M%S)}"; fi

exit 0