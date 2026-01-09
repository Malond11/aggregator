#!/bin/bash
# Verification script for OTEL layer with extension

set -e

LAYER_ZIP="otel-generic-lambda-LAYER-v2.zip"

echo "=========================================="
echo "OTEL Layer + Extension Verification"
echo "=========================================="
echo ""

# Check if zip exists
if [ ! -f "$LAYER_ZIP" ]; then
    echo "❌ ERROR: $LAYER_ZIP not found"
    echo "Run ./build_layer.sh first"
    exit 1
fi

echo "✅ Layer zip exists: $LAYER_ZIP"

# Check size
SIZE=$(du -h "$LAYER_ZIP" | cut -f1)
echo "   Size: $SIZE"
echo ""

# Check python directory
echo "Checking layer contents..."
PYTHON_FILES=$(unzip -l "$LAYER_ZIP" | grep -c "^.*python/" || true)
echo "✅ Python files: $PYTHON_FILES"

# Check otel_lambda module
if unzip -l "$LAYER_ZIP" | grep -q "python/otel_lambda/otel_lambda.py"; then
    echo "✅ otel_lambda module present"
else
    echo "❌ ERROR: otel_lambda module missing"
    exit 1
fi

# Check opentelemetry packages
if unzip -l "$LAYER_ZIP" | grep -q "python/opentelemetry/"; then
    echo "✅ OpenTelemetry SDK present"
else
    echo "❌ ERROR: OpenTelemetry SDK missing"
    exit 1
fi

# Check extensions directory
if unzip -l "$LAYER_ZIP" | grep -q "extensions/"; then
    echo "✅ Extensions directory present"
else
    echo "❌ WARNING: Extensions directory missing"
fi

# Check extension file
if unzip -l "$LAYER_ZIP" | grep -q "extensions/ata-platform-monitor"; then
    echo "✅ Platform monitor extension present"
    
    # Verify extension is executable in source
    if [ -x "extensions/ata-platform-monitor" ]; then
        echo "   Extension is executable ✓"
    else
        echo "   ⚠️  WARNING: Extension may not be executable in source"
    fi
else
    echo "❌ WARNING: Platform monitor extension missing"
fi

# Check for common issues
echo ""
echo "Checking for common issues..."

# Check if numpy present (should NOT be)
if unzip -l "$LAYER_ZIP" | grep -q "python/numpy/"; then
    echo "❌ WARNING: numpy found in layer (may conflict with Lambda function)"
else
    echo "✅ numpy not present (good - avoids conflicts)"
fi

# Check layer structure
echo ""
echo "Layer structure summary:"
echo "------------------------"
unzip -l "$LAYER_ZIP" | head -n 20

echo ""
echo "=========================================="
echo "Verification complete!"
echo "=========================================="
echo ""
echo "Next steps:"
echo "1. Publish layer:"
echo "   aws lambda publish-layer-version \\"
echo "     --layer-name otel-generic-lambda-LAYER-v2 \\"
echo "     --description 'OTEL Layer v2 with Platform Monitor Extension' \\"
echo "     --zip-file fileb://$LAYER_ZIP \\"
echo "     --compatible-runtimes python3.11 python3.12 python3.13 \\"
echo "     --region us-east-1"
echo ""
echo "2. Attach to Lambda (single layer):"
echo "   aws lambda update-function-configuration \\"
echo "     --function-name your-ata-function \\"
echo "     --layers arn:aws:lambda:REGION:ACCOUNT:layer:otel-generic-lambda-LAYER-v2:VERSION"
echo ""
