#!/bin/bash

# create_issue_from_md.sh
# Creates GitHub issues from markdown documentation files
#
# Usage:
#   ./create_issue_from_md.sh <markdown_file> [--close] [--dry-run]
#
# Options:
#   --close     Auto-close the issue after creation (for already-resolved issues)
#   --dry-run   Show what would be created without actually creating it
#
# Expected markdown format:
#   - First H1 (# Title) becomes the issue title (without "Issue:" prefix if present)
#   - Issue Type emoji determines labels (🐛=bug, ✨=enhancement, 📝=documentation)
#   - Priority emoji determines priority label (🔴=p1, 🟠=p2, 🟡=p3)
#   - Resolution status (✅ Fixed, ⏳ In Progress) determines if auto-closable
#   - Full content becomes issue body

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Parse arguments
MD_FILE=""
AUTO_CLOSE=false
DRY_RUN=false

while [[ $# -gt 0 ]]; do
    case $1 in
        --close)
            AUTO_CLOSE=true
            shift
            ;;
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        *)
            if [[ -z "$MD_FILE" ]]; then
                MD_FILE="$1"
            else
                echo -e "${RED}Error: Unknown argument '$1'${NC}"
                exit 1
            fi
            shift
            ;;
    esac
done

# Validate input
if [[ -z "$MD_FILE" ]]; then
    echo -e "${RED}Error: No markdown file specified${NC}"
    echo ""
    echo "Usage: $0 <markdown_file> [--close] [--dry-run]"
    echo ""
    echo "Options:"
    echo "  --close     Auto-close the issue after creation"
    echo "  --dry-run   Show what would be created without creating it"
    exit 1
fi

if [[ ! -f "$MD_FILE" ]]; then
    echo -e "${RED}Error: File not found: $MD_FILE${NC}"
    exit 1
fi

# Check if gh CLI is installed
if ! command -v gh &> /dev/null; then
    echo -e "${RED}Error: GitHub CLI (gh) is not installed${NC}"
    echo "Install it from: https://cli.github.com/"
    exit 1
fi

# Extract title (first H1, remove "Issue:" prefix if present)
TITLE=$(grep -m 1 '^# ' "$MD_FILE" | sed 's/^# //' | sed 's/^Issue: //' | sed 's/^Issue – //')

if [[ -z "$TITLE" ]]; then
    echo -e "${RED}Error: No title found (no H1 heading in markdown)${NC}"
    exit 1
fi

# Read full file content for body
BODY=$(cat "$MD_FILE")

# Detect labels from content
LABELS=()

# Issue type detection
if echo "$BODY" | grep -q "🐛.*Bug"; then
    LABELS+=("bug")
elif echo "$BODY" | grep -q "✨.*Enhancement\|✨.*Feature"; then
    LABELS+=("enhancement")
elif echo "$BODY" | grep -q "📝.*Documentation"; then
    LABELS+=("documentation")
fi

# Priority detection
if echo "$BODY" | grep -q "🔴.*High\|Priority.*P1\|priority:p1"; then
    LABELS+=("priority:p1")
elif echo "$BODY" | grep -q "🟠.*Medium\|Priority.*P2\|priority:p2"; then
    LABELS+=("priority:p2")
elif echo "$BODY" | grep -q "🟡.*Low\|Priority.*P3"; then
    LABELS+=("priority:p2")  # Use p2 if p3 doesn't exist
fi

# Check if already resolved (for auto-close logic)
IS_RESOLVED=false
if echo "$BODY" | grep -q "Status.*✅.*Fixed\|Resolution.*✅.*Fixed"; then
    IS_RESOLVED=true
fi

# Build label string
LABEL_STRING=""
if [[ ${#LABELS[@]} -gt 0 ]]; then
    LABEL_STRING=$(IFS=,; echo "${LABELS[*]}")
fi

# Extract branch and commit info for close comment (macOS compatible)
BRANCH=$(echo "$BODY" | grep -o "Branch.*:\s*\`[^\`]*\`" | sed 's/.*`\([^`]*\)`.*/\1/' || echo "")
COMMIT=$(echo "$BODY" | grep -oE "Commit.*:\s*[a-f0-9]{7,40}" | grep -oE "[a-f0-9]{7,40}" || echo "")
RESOLUTION_SECTION=$(echo "$BODY" | sed -n '/## Resolution/,/^##\|^---/p' | grep -v "^##\|^---")

# Display what will be created
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}GitHub Issue Creation${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo -e "${YELLOW}Title:${NC}    $TITLE"
echo -e "${YELLOW}Labels:${NC}   ${LABEL_STRING:-none}"
echo -e "${YELLOW}Source:${NC}   $MD_FILE"
echo -e "${YELLOW}Resolved:${NC} $IS_RESOLVED"
if [[ "$AUTO_CLOSE" == true ]] && [[ "$IS_RESOLVED" == true ]]; then
    echo -e "${YELLOW}Action:${NC}   Create and auto-close"
else
    echo -e "${YELLOW}Action:${NC}   Create only"
fi
echo ""

if [[ "$DRY_RUN" == true ]]; then
    echo -e "${YELLOW}[DRY RUN] Would create issue with this content:${NC}"
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "$BODY" | head -20
    echo "..."
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    exit 0
fi

# Create the issue
echo -e "${BLUE}Creating issue...${NC}"

if [[ -n "$LABEL_STRING" ]]; then
    ISSUE_URL=$(gh issue create --title "$TITLE" --label "$LABEL_STRING" --body "$BODY")
else
    ISSUE_URL=$(gh issue create --title "$TITLE" --body "$BODY")
fi

ISSUE_NUMBER=$(echo "$ISSUE_URL" | grep -oE '/issues/[0-9]+' | grep -oE '[0-9]+')

echo -e "${GREEN}✓ Issue created: $ISSUE_URL${NC}"

# Auto-close if requested and issue is resolved
if [[ "$AUTO_CLOSE" == true ]] && [[ "$IS_RESOLVED" == true ]]; then
    echo ""
    echo -e "${BLUE}Auto-closing resolved issue...${NC}"

    # Build close comment
    CLOSE_COMMENT="This issue has been resolved"

    if [[ -n "$BRANCH" ]]; then
        CLOSE_COMMENT="$CLOSE_COMMENT on branch \`$BRANCH\`"
    fi

    if [[ -n "$COMMIT" ]]; then
        CLOSE_COMMENT="$CLOSE_COMMENT in commit $COMMIT"
    fi

    CLOSE_COMMENT="$CLOSE_COMMENT.

$RESOLUTION_SECTION

No further action required."

    gh issue close "$ISSUE_NUMBER" --comment "$CLOSE_COMMENT"
    echo -e "${GREEN}✓ Issue closed${NC}"
fi

echo ""
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}Done!${NC}"
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
