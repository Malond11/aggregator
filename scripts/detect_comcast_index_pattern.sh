#!/bin/bash

# Comcast Pre-Production Index Pattern Detection Script
# Determines the actual index pattern used by Comcast OTEL layer for ATA

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

echo -e "${BLUE}🔍 Comcast Pre-Production Index Pattern Detection${NC}"
echo

# Check if environment variables indicate pre-production
ENVIRONMENT=$(echo "$ENVIRONMENT" | tr '[:lower:]' '[:upper:]' | tr '[:upper:]' '[:lower:]')
SERVICE_NAME=$(echo "$OTEL_SERVICE_NAME" | tr '[:lower:]' '[:upper:]' | tr '[:upper:] '[:lower:]')

echo -e "${BLUE}Environment: ${ENVIRONMENT}${NC}"
echo -e "${BLUE}Service Name: ${SERVICE_NAME}${NC}"

if [ "$ENVIRONMENT" = "PRE-PROD" ] || [ "$ENVIRONMENT" = "PREPROD" ]; then
    echo -e "${YELLOW}✅ Pre-production environment detected${NC}"
elif [ "$ENVIRONMENT" = "PRODUCTION" ]; then
    echo -e "${YELLOW}✅ Production environment detected${NC}"
else
    echo -e "${YELLOW}⚠️ Environment: $ENVIRONMENT${NC}"
fi

# Predicted Comcast index pattern
PREDICTED_INDEX="logz-oass-${SERVICE_NAME}*"

echo -e "${BLUE}📊 Predicted Index Pattern: ${PREDICTED_INDEX}${NC}"

# Check if Elasticsearch is available and accessible
ES_HOST=${ELASTICSEARCH_HOST:-localhost:9200}
ES_USER=${ELASTICSEARCH_USERNAME:-elastic}
ES_PASS=${ELASTICSEARCH_PASSWORD:-ata-elastic-password}

echo -e "${BLUE}🔍 Testing Elasticsearch connectivity...${NC}"

if command -v curl -s -u "$ES_USER:$ES_PASS" "$ES_HOST" >/dev/null 2>&1; then
    echo -e "${GREEN}✅ Elasticsearch is reachable${NC}"
    ES_AVAILABLE=true
else
    echo -e "${RED}❌ Cannot connect to Elasticsearch${NC}    "
    echo -e "${RED}   - Check network connectivity${NC}"
    echo -e "${RED}   - Verify credentials${NC}"
    echo -e "${RED}   - Check if service is running${NC}"
    exit 1
fi

# Function to check for index pattern matching
check_index_pattern() {
    local pattern="$1"
    echo
    echo -e "${BLUE}🔍 Checking for indices matching: ${pattern}${NC}"
    
    # Get all indices that contain the pattern
    INDICES=$(curl -s -u "$ES_USER:$ES_PASS" "$ES_HOST/_cat/indices?format=json" | jq -r '.[] | select(.index | test("$pattern")) | .index')
    
    if [ -z "$INDICES" ]; then
        echo -e "${YELLOW}   ⚠️ No indices found matching: ${pattern}${NC}"
        echo -e "${YELLOW}   This could indicate:${NC}"
        echo -e "${YELLOW}     - No Lambda has been invoked yet in this environment${NC}"
        echo -e "${YELLOW}     - Different index pattern in use${NC}"
        echo -e "${YELLOW}     - Access permissions issue${NC}"
        return 0
    fi
    
    echo -e "${GREEN}   ✅ Found indices matching pattern${NC}"
    
    # Show first few indices as examples
    echo -e "${BLUE}   Sample indices:${NC}"
    echo "$INDICES" | head -5
    
    # Count total matching indices
    TOTAL=$(echo "$INDICES" | wc -l | cut -d' -f 1)
    echo -e "${BLUE}   Total matching indices: $TOTAL${NC}"
    
    # Get most recent index to analyze structure
    LATEST_INDEX=$(echo "$INDICES" | sort -r | head -1)
    echo
    echo -e "${BLUE}🔍 Analyzing latest index: $LATEST_INDEX${NC}"
    
    # Get sample document structure
    SAMPLE=$(curl -s -u "$ES_USER:$ES_PASS" "$ES_HOST/$LATEST_INDEX/_search?size=1" | jq '.hits.hits[0]._source' 2>/dev/null)
    
    if [ -n "$SAMPLE" ]; then
        echo -e "${BLUE}   Sample document structure:${NC}"
        echo "$SAMPLE" | jq -r 'keys | .[]' 2>/dev/null
        echo
        echo -e "${BLUE}   Key fields found:${NC}"
        
        # Check for ECS compliance
        if echo "$SAMPLE" | jq -e '.ecs.version' 2>/dev/null; then
            echo -e "${GREEN}   ✅ ECS version field present${NC}"
            echo -e "${BLUE}   Found: $(echo "$SAMPLE" | jq -r '.ecs.version')${NC}"
        else
            echo -e "${YELLOW}   ⚠️ No ecs.version field found${NC}"
        fi
        
        # Check for service identification
        if echo "$SAMPLE" | jq -e '.service.name' 2>/dev/null; then
            echo -e "${GREEN}   ✅ service.name field present${NC}"
            echo -e "${BLUE}   Found: $(echo "$SAMPLE" | jq -r '.service.name')${NC}"
        else
            echo -e "${YELLOW}   ⚠️ No service.name field found${NC}"
        fi
        
        # Check for log.level ECS compliance  
        if echo "$SAMPLE" | jq -e '.log.level' 2>/dev/null; then
            echo -e "${GREEN}   ✅ log.level field present (ECS 8.6+)${NC}"
            echo -e "${BLUE}   Found: $(echo "$FILE" | jq -r '.log.level')${NC}"
        else
            echo -e "${YELLOW}   ⚠️ No log.level field found${NC}"
            echo -e "${YELLOW}   May be using legacy field names${NC}"
        fi
    else
        echo -e "${RED}   ⚠️ Unable to retrieve sample document${NC}"
    fi
    
    return 1
}

# Check for alternative patterns if main pattern not found
if check_index_pattern "$PREDICTED_INDEX"; then
    echo
    echo -e "${GREEN}✅ SUCCESS: Predicted index pattern is confirmed${NC}"
    echo
    
    # Also check for any additional ATA-related indices that might exist
    echo
    echo -e "${BLUE}🔍 Checking for additional ATA-related indices...${NC}"
    
    # Check for other ATA patterns that might exist
    OTHER_PATTERNS=("logz-oass-ata-*" "logz-oass-ata-*" "logz-*" "ecs-*")
    
    for pattern in "${OTHER_PATTERNS[@]}"; do
        if [ "$pattern" != "$PREDICTED_INDEX" ]; then
            echo -e "${BLUE}🔍 Checking alternative pattern: $pattern${NC}"
            if check_index_pattern "$pattern"; then
                echo -e "${YELLOW}   ⚠️ Alternative pattern found: $pattern${NC}"
                echo -e "${YELLOW}   Consider updating Grafana datasource if needed${NC}"
            fi
        fi
    done
else
    echo
    echo -e "${RED}❌ CRITICAL: No indices found with predicted pattern: $PREDICTED_INDEX${NC}"
    echo
    echo -e "${YELLOW}⚠️ Alternative patterns to test:${NC}"
    echo -e "${YELLOW}   - logz-oass-ata-*${NC}"
    echo -e "${YELLOW}   - logz-oass-ata-*${NC}"  
    echo -e "${YELLOW}   - logz-*${NC}"
    echo
    echo -e "${BLUE}💡 Next steps:${NC}"
    echo
    echo -e "${YELLOW}   1. Ensure Lambda has Comcast OTEL layer attached${NC}"
    echo -e "${YELLOW}   2. Check OTEL_EXPORTER_OTLP_ENDPOINT environment variable${NC}"
    echo -e "${YELLOW}   3. Verify environment is set to pre-production${NC}"
    echo
    echo -e "${YELLOW}   4. Run this script after Lambda invocation${NC}"
    echo -e "${YELLOW}   5. Contact Comcast observability team if issue persists${NC}"
fi

echo
echo
echo -e "${GREEN}🎯 Analysis Complete${NC}"
echo -e "${BLUE}📋 Recommended Grafana Configuration:${NC}"
echo
echo -e "${GREEN}index: \"logz-oass-ata-logs*\"${NC}"
echo -echo "${GREEN}index: \"logz-oass-ata-results*\"${NC}"
echo
echo -e "${YELLOW}💡 Note: These patterns assume Comcast follows the convention${NC}"
echo -e "${YELLOW}⚠️  Actual pattern may vary - run after first Lambda invocation${NC}"
