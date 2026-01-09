#!/bin/bash
# setup_local_only_files.sh
# 
# Marks AI assistant configuration files and directories with git skip-worktree
# to prevent them from being committed while keeping them visible to AI tools.
#
# Usage:
#   ./scripts/setup_local_only_files.sh           # Mark files as local-only
#   ./scripts/setup_local_only_files.sh --undo    # Undo skip-worktree flags
#   ./scripts/setup_local_only_files.sh --list    # List marked files

set -e

# Color output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Files to mark
FILES=(
    "AGENTS.md"
    "CLAUDE.md"
    "GEMINI.md"
)

# Directories to mark (all files within)
DIRECTORIES=(
    ".agent"
    ".claude"
    ".factory"
    "conductor"
    ".gemini"
    ".openai"
    ".opencode"
    ".beads"
)

# Function to print colored output
print_status() {
    echo -e "${GREEN}✓${NC} $1"
}

print_error() {
    echo -e "${RED}✗${NC} $1"
}

print_info() {
    echo -e "${BLUE}ℹ${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}⚠${NC} $1"
}

# Function to check if files are tracked in git
check_tracked() {
    local tracked_files=()
    
    # Check individual files
    for file in "${FILES[@]}"; do
        if [ -f "$file" ] && git ls-files --error-unmatch "$file" &>/dev/null; then
            tracked_files+=("$file")
        fi
    done
    
    # Check directories
    for dir in "${DIRECTORIES[@]}"; do
        if [ -d "$dir" ]; then
            while IFS= read -r file; do
                tracked_files+=("$file")
            done < <(git ls-files "$dir" 2>/dev/null)
        fi
    done
    
    echo "${tracked_files[@]}"
}

# Function to uncommit tracked files (keeps local copies)
uncommit_files() {
    local files_to_uncommit=()
    local count=0
    
    echo ""
    print_info "Checking for tracked files..."
    
    # Check individual files
    for file in "${FILES[@]}"; do
        if [ -f "$file" ] && git ls-files --error-unmatch "$file" &>/dev/null; then
            files_to_uncommit+=("$file")
        fi
    done
    
    # Check directories
    for dir in "${DIRECTORIES[@]}"; do
        if [ -d "$dir" ]; then
            local dir_files=$(git ls-files "$dir" 2>/dev/null)
            if [ -n "$dir_files" ]; then
                files_to_uncommit+=("$dir")
            fi
        fi
    done
    
    if [ ${#files_to_uncommit[@]} -eq 0 ]; then
        print_status "No tracked files found - nothing to uncommit"
        echo ""
        return 0
    fi
    
    echo ""
    print_warning "Found ${#files_to_uncommit[@]} tracked item(s) that need to be removed from git:"
    for item in "${files_to_uncommit[@]}"; do
        echo "  • $item"
    done
    echo ""
    
    read -p "Remove these from git tracking? (keeps local files) [y/N]: " -n 1 -r
    echo ""
    
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        print_warning "Uncommit cancelled"
        echo ""
        return 1
    fi
    
    echo ""
    print_info "Removing from git (local files preserved)..."
    echo ""
    
    # Remove files from git
    for file in "${FILES[@]}"; do
        if [ -f "$file" ] && git ls-files --error-unmatch "$file" &>/dev/null; then
            if git rm --cached "$file" 2>/dev/null; then
                print_status "Uncommitted: $file"
                ((count++))
            fi
        fi
    done
    
    # Remove directories from git
    for dir in "${DIRECTORIES[@]}"; do
        if [ -d "$dir" ]; then
            local dir_files=$(git ls-files "$dir" 2>/dev/null)
            if [ -n "$dir_files" ]; then
                if git rm -r --cached "$dir" 2>/dev/null; then
                    print_status "Uncommitted: $dir/"
                    ((count++))
                fi
            fi
        fi
    done
    
    if [ $count -gt 0 ]; then
        echo ""
        print_status "Removed $count item(s) from git tracking"
        echo ""
        print_info "Next steps:"
        echo "  1. Review changes: git status"
        echo "  2. Commit removal: git commit -m 'Remove AI assistant config from tracking'"
        echo "  3. Mark as local-only: $0"
        echo ""
    fi
    
    return 0
}

# Function to mark files with skip-worktree
mark_files() {
    # First, check if any files are tracked
    local tracked=$(check_tracked)
    
    if [ -n "$tracked" ]; then
        echo ""
        print_warning "Some files are still tracked in git!"
        echo ""
        echo "Tracked files/directories:"
        for item in $tracked; do
            echo "  • $item"
        done
        echo ""
        print_info "You must uncommit them first before marking as local-only"
        echo ""
        read -p "Uncommit these files now? (keeps local files) [y/N]: " -n 1 -r
        echo ""
        
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            uncommit_files
            if [ $? -ne 0 ]; then
                return 1
            fi
            echo ""
            print_warning "Please commit the removal and then run this script again"
            echo ""
            return 1
        else
            print_warning "Skipping uncommit - files must be uncommitted before marking"
            echo ""
            return 1
        fi
    fi
    local count=0
    
    echo ""
    print_info "Marking files as local-only (skip-worktree)..."
    echo ""
    
    # Mark individual files
    for file in "${FILES[@]}"; do
        if [ -f "$file" ]; then
            if git update-index --skip-worktree "$file" 2>/dev/null; then
                print_status "$file"
                ((count++))
            else
                print_warning "$file (already marked or not in git)"
            fi
        else
            print_error "$file (not found)"
        fi
    done
    
    # Mark files in directories
    for dir in "${DIRECTORIES[@]}"; do
        if [ -d "$dir" ]; then
            print_info "Processing directory: $dir/"
            local dir_count=0
            while IFS= read -r -d '' file; do
                if git update-index --skip-worktree "$file" 2>/dev/null; then
                    echo "  ✓ $file"
                    ((count++))
                    ((dir_count++))
                fi
            done < <(find "$dir" -type f -print0)
            
            if [ $dir_count -eq 0 ]; then
                print_warning "  No files found in $dir/"
            fi
        else
            print_error "$dir/ (directory not found)"
        fi
    done
    
    echo ""
    print_status "Marked $count file(s) as local-only"
    echo ""
    print_info "These files will not be committed to git but remain visible to AI tools"
}

# Function to undo skip-worktree
undo_marks() {
    local count=0
    
    echo ""
    print_info "Removing skip-worktree flags..."
    echo ""
    
    # Undo individual files
    for file in "${FILES[@]}"; do
        if [ -f "$file" ]; then
            if git update-index --no-skip-worktree "$file" 2>/dev/null; then
                print_status "$file (unmarked)"
                ((count++))
            else
                print_warning "$file (not marked or not in git)"
            fi
        fi
    done
    
    # Undo files in directories
    for dir in "${DIRECTORIES[@]}"; do
        if [ -d "$dir" ]; then
            print_info "Processing directory: $dir/"
            while IFS= read -r -d '' file; do
                if git update-index --no-skip-worktree "$file" 2>/dev/null; then
                    echo "  ✓ $file (unmarked)"
                    ((count++))
                fi
            done < <(find "$dir" -type f -print0)
        fi
    done
    
    echo ""
    print_status "Removed skip-worktree from $count file(s)"
}

# Function to list marked files
list_marked() {
    echo ""
    print_info "Files marked with skip-worktree:"
    echo ""
    
    # List all files with skip-worktree flag (S in first column)
    local marked_files=$(git ls-files -v | grep '^S' | cut -c3-)
    
    if [ -z "$marked_files" ]; then
        print_warning "No files are currently marked with skip-worktree"
    else
        echo "$marked_files" | while read -r file; do
            # Highlight files/dirs from our lists
            if [[ " ${FILES[@]} " =~ " ${file} " ]] || \
               [[ " ${DIRECTORIES[@]} " =~ " $(echo "$file" | cut -d'/' -f1) " ]]; then
                print_status "$file"
            else
                echo "  • $file"
            fi
        done
    fi
    echo ""
}

# Main script logic
case "${1:-}" in
    --uncommit)
        uncommit_files
        ;;
    --undo)
        undo_marks
        ;;
    --list)
        list_marked
        ;;
    --help|-h)
        echo ""
        echo "Usage: $0 [o   Mark files/directories as local-only (skip-worktree)"
        echo "               Checks if files are tracked first and prompts to uncommit"
        echo "  --uncommit   Remove files from git tracking (keeps local copies)"
        echo "  --undo       Remove skip-worktree flags"
        echo "  --list       List all files marked with skip-worktree"
        echo "  --help       Mark files/directories as local-only (skip-worktree)"
        echo "  --undo    Remove skip-worktree flags"
        echo "  --list    List all files marked with skip-worktree"
        echo "  --help    Show this help message"
        echo ""
        echo "Configured files:"
        for file in "${FILES[@]}"; do
            echo "  • $file"
        done
        echo ""
        echo "Configured directories:"
        for dir in "${DIRECTORIES[@]}"; do
            echo "  • $dir/"
        done
        echo ""
        ;;
    "")
        mark_files
        ;;
    *)
        print_error "Unknown option: $1"
        echo "Use --help for usage information"
        exit 1
        ;;
esac
