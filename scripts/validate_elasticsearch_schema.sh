#!/bin/bash
#
# Elasticsearch Schema Validation Script
# Validates that ATA can work with the Comcast OTEL layer's predetermined Elasticsearch schema
# 
# Usage: ./validate_elasticsearch_schema.sh [elasticsearch_url] [username] [password]
# Example: ./validate_elasticsearch_schema.sh http://elasticsearch:9200 elastic password123
#

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Configuration
ES_URL="${1:-http://localhost:9200}"
ES_USER="${2:-elastic}"
ES_PASSWORD="${3:-}"
ES_AUTH=""

if [ -n "$ES_PASSWORD" ]; then
    ES_AUTH="-u ${ES_USER}:${ES_PASSWORD}"
fi

echo -e "${BLUE}================================================${NC}"
echo -e "${BLUE}Elasticsearch Schema Validation for ATA${NC}"
echo -e "${BLUE}================================================${NC}"
echo ""
echo "Elasticsearch URL: $ES_URL"
echo "Authentication: ${ES_USER}:***"
echo ""

# Function to print section header
print_header() {
    echo ""
    echo -e "${BLUE}>>> $1${NC}"
}

# Function to print success
print_success() {
    echo -e "${GREEN}✓ $1${NC}"
}

# Function to print warning
print_warning() {
    echo -e "${YELLOW}⚠ $1${NC}"
}

# Function to print error
print_error() {
    echo -e "${RED}✗ $1${NC}"
}

# ============================================================================
# 1. Check Elasticsearch Connectivity
# ============================================================================

print_header "1. Testing Elasticsearch Connectivity"

response=$(curl -s -w "\n%{http_code}" $ES_AUTH "$ES_URL/_cluster/health")
http_code=$(echo "$response" | tail -n1)
body=$(echo "$response" | sed '$d')

if [ "$http_code" = "200" ]; then
    print_success "Elasticsearch is reachable"
    cluster_status=$(echo "$body" | grep -o '"status":"[^"]*"' | cut -d'"' -f4)
    echo "  Cluster Status: $cluster_status"
else
    print_error "Cannot connect to Elasticsearch (HTTP $http_code)"
    echo "  Response: $body"
    exit 1
fi

# ============================================================================
# 2. List All ATA-related Indices
# ============================================================================

print_header "2. Discovering ATA Indices"

indices=$(curl -s $ES_AUTH "$ES_URL/_cat/indices?format=json" | jq -r '.[] | select(.index | contains("ata")) | .index')

if [ -z "$indices" ]; then
    print_warning "No indices found matching 'ata' pattern"
    echo "  All available indices:"
    curl -s $ES_AUTH "$ES_URL/_cat/indices?h=index" | head -20
else
    print_success "Found ATA indices:"
    echo "$indices" | while read idx; do
        echo "  - $idx"
    done
fi

# ============================================================================
# 3. Check Index Mappings
# ============================================================================

print_header "3. Analyzing Field Mappings"

# Find the first ATA index
first_index=$(echo "$indices" | head -1)

if [ -z "$first_index" ]; then
    print_warning "Cannot analyze mappings - no ATA indices found yet"
    echo "  (Deploy Lambda first to generate logs)"
else
    echo "Analyzing index: $first_index"
    echo ""
    
    # Get mapping
    mapping=$(curl -s $ES_AUTH "$ES_URL/$first_index/_mapping")
    
    # Extract field names
    fields=$(echo "$mapping" | jq -r '.[] | .mappings.properties | keys[]' 2>/dev/null || echo "")
    
    if [ -z "$fields" ]; then
        print_warning "Could not extract fields from mapping"
        echo "  Raw mapping:"
        echo "$mapping" | jq '.' || echo "$mapping"
    else
        print_success "Index fields:"
        echo "$fields" | while read field; do
            # Get field type
            field_type=$(echo "$mapping" | jq -r ".[] | .mappings.properties.\"$field\".type // \"nested/object\"" 2>/dev/null)
            echo "  - $field ($field_type)"
        done
    fi
fi

# ============================================================================
# 4. Check Critical OTEL Fields
# ============================================================================

print_header "4. Validating OTEL Standard Fields"

critical_fields=(
    "@timestamp"
    "timestamp"
    "time"
    "message"
    "body"
    "severity_text"
    "level"
    "severity"
)

# Extract actual fields from index
actual_fields=$(echo "$mapping" | jq -r '.[] | .mappings.properties | keys[]' 2>/dev/null || echo "")

echo "Looking for OTEL standard fields..."
echo ""

timestamp_found=false
message_found=false
severity_found=false

for field in "${critical_fields[@]}"; do
    if echo "$actual_fields" | grep -q "^$field$"; then
        if [[ "$field" == "@timestamp" ]] || [[ "$field" == "timestamp" ]] || [[ "$field" == "time" ]]; then
            timestamp_found=true
            print_success "Timestamp field found: $field"
        elif [[ "$field" == "message" ]] || [[ "$field" == "body" ]]; then
            message_found=true
            print_success "Message field found: $field"
        elif [[ "$field" == "severity_text" ]] || [[ "$field" == "level" ]] || [[ "$field" == "severity" ]]; then
            severity_found=true
            print_success "Severity field found: $field"
        fi
    fi
done

if [ "$timestamp_found" = false ]; then
    print_error "No timestamp field found (@timestamp, timestamp, or time)"
fi

if [ "$message_found" = false ]; then
    print_error "No message field found (message or body)"
fi

if [ "$severity_found" = false ]; then
    print_error "No severity field found (severity_text, level, or severity)"
fi

# ============================================================================
# 5. Check for ATA Custom Fields
# ============================================================================

print_header "5. Validating ATA Custom Fields"

custom_fields=(
    "run_id"
    "feature"
    "partner"
    "platform"
    "base_version"
    "compare_version"
)

echo "Looking for ATA-specific VTC context fields..."
echo ""

# Check if custom fields are nested or at root
nested_attributes=$(echo "$mapping" | jq -r '.[] | .mappings.properties.attributes // empty' 2>/dev/null)

if [ -n "$nested_attributes" ]; then
    print_success "Found 'attributes' object for nested custom fields"
    nested_field_names=$(echo "$mapping" | jq -r '.[] | .mappings.properties.attributes.properties | keys[]' 2>/dev/null || echo "")
    echo "  Nested fields:"
    echo "$nested_field_names" | while read field; do
        [ -n "$field" ] && echo "    - $field"
    done
else
    print_warning "'attributes' object not found - checking for root-level fields"
    echo "  Root-level ATA fields found:"
    echo "$actual_fields" | grep -E "run_id|feature|partner|platform|version" || print_warning "No ATA-specific fields found yet"
fi

# ============================================================================
# 6. Sample Document Analysis
# ============================================================================

print_header "6. Sample Document Structure"

if [ -n "$first_index" ]; then
    sample=$(curl -s $ES_AUTH "$ES_URL/$first_index/_search?size=1" | jq '.hits.hits[0]._source' 2>/dev/null)
    
    if [ -z "$sample" ] || [ "$sample" = "null" ]; then
        print_warning "No documents found in index yet"
    else
        print_success "Sample document structure:"
        echo "$sample" | jq '.' | head -50
    fi
fi

# ============================================================================
# 7. Check Data View Configuration
# ============================================================================

print_header "7. Verifying Kibana Data View Configuration"

# Try to list data views from Kibana (if accessible)
if command -v curl &> /dev/null; then
    echo "Note: Data view verification requires Kibana access"
    echo "Recommended configuration based on discovered indices:"
    echo ""
    
    if [ -n "$indices" ]; then
        # Extract pattern (e.g., "ata-logs-*" from "ata-logs-2025.12.08")
        pattern=$(echo "$indices" | head -1 | sed 's/-[0-9]*\.[0-9]*\.[0-9]*$/-*/')
        echo "  Data view name: ATA Logs"
        echo "  Index pattern: $pattern"
        echo "  Time field: @timestamp (or actual timestamp field found above)"
        echo "  Log level field: severity_text (or actual severity field found above)"
        echo "  Log message field: message (or actual message field found above)"
    fi
fi

# ============================================================================
# 8. Configuration File Recommendations
# ============================================================================

print_header "8. Configuration Update Recommendations"

if [ -n "$first_index" ]; then
    actual_pattern=$(echo "$first_index" | sed 's/-[0-9]*\.[0-9]*\.[0-9]*$/-*/')
    
    echo "Update these files with discovered schema:"
    echo ""
    echo "1. observability/otel-collector-config.yaml:"
    echo "   logs_index: \"$actual_pattern\""
    echo ""
    echo "2. observability/grafana-provisioning/datasources/elasticsearch.yml:"
    echo "   index: \"$actual_pattern\""
    echo ""
    echo "3. Field names (verify from sample documents above)"
    echo ""
fi

# ============================================================================
# Summary
# ============================================================================

print_header "Summary"

echo "VALIDATION CHECKLIST:"
echo ""
echo "☐ Elasticsearch is reachable"
echo "☐ ATA indices exist (check pattern above)"
echo "☐ Timestamp field identified"
echo "☐ Message field identified"
echo "☐ Severity field identified"
echo "☐ ATA custom fields (run_id, feature, etc.) present"
echo "☐ Data view can be created in Kibana"
echo "☐ Configuration files updated"
echo ""
echo "For detailed findings, see: docs/ELASTICSEARCH_FIELD_MAPPING_INVESTIGATION.md"
echo ""

