#!/bin/bash
# Build script for OTEL Generic Lambda Layer v2
# Creates a zip file ready for Lambda layer upload

set -e  # Exit on error

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAYER_NAME="otel-generic-lambda-LAYER-v2"
OUTPUT_ZIP="${SCRIPT_DIR}/${LAYER_NAME}.zip"
PYTHON_DIR="${SCRIPT_DIR}/python"

echo "=========================================="
echo "Building ${LAYER_NAME}"
echo "=========================================="

# Clean previous build
echo "[1/5] Cleaning previous build..."
rm -rf "${PYTHON_DIR}/opentelemetry"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/google" 2>/dev/null || true
rm -rf "${PYTHON_DIR}/protobuf"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/requests"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/urllib3"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/certifi"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/charset_normalizer"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/idna"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/Deprecated"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/deprecated"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/wrapt"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/packaging"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/importlib_metadata"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/zipp"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/typing_extensions"* 2>/dev/null || true
rm -rf "${PYTHON_DIR}/*.dist-info" 2>/dev/null || true
rm -rf "${PYTHON_DIR}/__pycache__" 2>/dev/null || true
rm -rf "${PYTHON_DIR}/bin" 2>/dev/null || true
rm -f "${OUTPUT_ZIP}" 2>/dev/null || true

# Create python directory if needed
mkdir -p "${PYTHON_DIR}"

# Install dependencies
echo "[2/5] Installing dependencies..."
python3 -m pip install \
    --target "${PYTHON_DIR}" \
    --platform manylinux2014_x86_64 \
    --implementation cp \
    --python-version 3.10 \
    --only-binary=:all: \
    --upgrade \
    -r "${SCRIPT_DIR}/requirements.txt" 2>&1 | grep -v "already satisfied" || true

# If platform-specific install fails, fall back to regular install
if [ ! -d "${PYTHON_DIR}/opentelemetry" ]; then
    echo "[2/5] Falling back to regular pip install..."
    python3 -m pip install \
        --target "${PYTHON_DIR}" \
        --upgrade \
        -r "${SCRIPT_DIR}/requirements.txt" 2>&1 | grep -v "already satisfied" || true
fi

# Verify otel_lambda module exists
echo "[3/5] Verifying otel_lambda module..."
if [ ! -f "${PYTHON_DIR}/otel_lambda/otel_lambda.py" ]; then
    echo "ERROR: otel_lambda module not found at ${PYTHON_DIR}/otel_lambda/"
    exit 1
fi

# Clean up unnecessary files to reduce layer size
# NOTE: Keep .dist-info directories! OpenTelemetry needs entry_points metadata
echo "[4/5] Cleaning up unnecessary files..."
find "${PYTHON_DIR}" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find "${PYTHON_DIR}" -type d -name "tests" -exec rm -rf {} + 2>/dev/null || true
find "${PYTHON_DIR}" -type d -name "test" -exec rm -rf {} + 2>/dev/null || true
find "${PYTHON_DIR}" -type f -name "*.pyc" -delete 2>/dev/null || true
find "${PYTHON_DIR}" -type f -name "*.pyo" -delete 2>/dev/null || true
rm -rf "${PYTHON_DIR}/bin" 2>/dev/null || true

# CRITICAL: Remove numpy if present - conflicts with Lambda runtime/ATA deployment
# Numpy gets pulled in as a transitive dependency but causes import errors when
# both the layer and main package have numpy
rm -rf "${PYTHON_DIR}/numpy"* 2>/dev/null || true

# Verify extension is executable
if [ -f "${SCRIPT_DIR}/extensions/ata-platform-monitor" ]; then
    echo "[4.5/5] Verifying extension is executable..."
    chmod +x "${SCRIPT_DIR}/extensions/ata-platform-monitor"
    if [ ! -x "${SCRIPT_DIR}/extensions/ata-platform-monitor" ]; then
        echo "WARNING: Extension is not executable. Making it executable..."
        chmod +x "${SCRIPT_DIR}/extensions/ata-platform-monitor"
    fi
    echo "Extension ready: extensions/ata-platform-monitor"
fi

# Create zip file (keep .dist-info for entry_points!)
echo "[5/5] Creating zip file..."
cd "${SCRIPT_DIR}"
if [ -d "${SCRIPT_DIR}/extensions" ]; then
    # Include both python/ and extensions/ directories
    zip -r "${OUTPUT_ZIP}" python extensions -x "*.pyc" -x "*__pycache__*"
else
    # Only python/ directory (backward compatibility)
    zip -r "${OUTPUT_ZIP}" python -x "*.pyc" -x "*__pycache__*"
fi

# Show result
ZIP_SIZE=$(du -h "${OUTPUT_ZIP}" | cut -f1)
echo ""
echo "=========================================="
echo "Build complete!"
echo "=========================================="
echo "Output: ${OUTPUT_ZIP}"
echo "Size: ${ZIP_SIZE}"
echo ""
echo "To upload to AWS Lambda:"
echo "  aws lambda publish-layer-version \\"
echo "    --layer-name ${LAYER_NAME} \\"
echo "    --description 'OTEL Generic Lambda Layer v2 with BatchLogRecordProcessor' \\"
echo "    --zip-file fileb://${OUTPUT_ZIP} \\"
echo "    --compatible-runtimes python3.10 python3.11 python3.12"
echo ""
echo "Or upload via AWS Console:"
echo "  1. Go to Lambda > Layers > Create layer"
echo "  2. Upload ${OUTPUT_ZIP}"
echo "  3. Set compatible runtimes: Python 3.10, 3.11, 3.12"
