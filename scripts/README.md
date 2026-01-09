# ATA Scripts

Utility scripts for managing the ATA project.

## GitHub Issue Management

### `create_issue_from_md.sh`

Automates GitHub issue creation from markdown documentation files.

#### Features

- Creates GitHub issues from structured markdown files
- Auto-detects labels from issue type and priority indicators
- Supports auto-closing for already-resolved issues
- Dry-run mode to preview before creating
- Extracts branch and commit info for resolution comments

#### Requirements

- [GitHub CLI](https://cli.github.com/) (`gh`) installed and authenticated
- Execute permission on the script (already set)

#### Usage

```bash
# Basic usage - create an issue
./scripts/create_issue_from_md.sh docs/my_issue.md

# Create and immediately close (for documenting already-fixed issues)
./scripts/create_issue_from_md.sh docs/my_issue.md --close

# Preview what would be created (without creating)
./scripts/create_issue_from_md.sh docs/my_issue.md --dry-run
```

#### Markdown Format

The script expects a structured markdown file with these conventions:

**Title**: First H1 heading becomes the issue title
```markdown
# Issue: Descriptive Title
```

**Issue Type**: Detected from emoji indicators
- 🐛 Bug Fix → `bug` label
- ✨ Enhancement → `enhancement` label
- 📝 Documentation → `documentation` label

**Priority**: Detected from emoji indicators
- 🔴 High / P1 → `priority:p1` label
- 🟠 Medium / P2 → `priority:p2` label
- 🟡 Low / P3 → `priority:p2` label (fallback)

**Resolution Status**: Detected from status indicator
- ✅ Fixed → Can be auto-closed with `--close` flag
- ⏳ In Progress → Will not auto-close

**Branch & Commit**: Automatically extracted for close comment
```markdown
- **Branch**: `fix/my-branch`
- **Commit**: abc1234
```

See `scripts/issue_template.md` for a complete example.

#### Examples

**Example 1: Document a bug that was already fixed**
```bash
./scripts/create_issue_from_md.sh docs/git_issue_combined_penetration_fix.md --close
```

This will:
1. Create issue #N with title, body, and labels
2. Immediately close it with resolution details
3. Extract branch/commit info from the markdown

**Example 2: Create an issue for work in progress**
```bash
./scripts/create_issue_from_md.sh docs/feature_speedtest_optimization.md
```

This creates the issue and leaves it open for tracking.

**Example 3: Preview before creating**
```bash
./scripts/create_issue_from_md.sh docs/my_issue.md --dry-run
```

Shows what would be created without actually creating it.

#### Output

The script provides colored, formatted output:

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
GitHub Issue Creation
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Title:    Bug: Penetration Filter Dropping Compare Data
Labels:   bug,priority:p1
Source:   docs/git_issue_combined_penetration_fix.md
Resolved: true
Action:   Create and auto-close

Creating issue...
✓ Issue created: https://github.com/org/repo/issues/20

Auto-closing resolved issue...
✓ Issue closed

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Done!
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

#### Template

Use `scripts/issue_template.md` as a starting point for new issue documents:

```bash
cp scripts/issue_template.md docs/my_new_issue.md
# Edit the file with your issue details
./scripts/create_issue_from_md.sh docs/my_new_issue.md
```

#### Troubleshooting

**"Error: GitHub CLI (gh) is not installed"**
- Install from: https://cli.github.com/
- Authenticate: `gh auth login`

**"Error: No title found"**
- Ensure your markdown has an H1 heading: `# Title`

**Labels not detected**
- Check that your markdown includes the emoji indicators
- Ensure Issue Type and Priority sections are present

**Auto-close not working**
- Verify Resolution section shows `✅ Fixed`
- Use `--close` flag explicitly

## Adding New Scripts

When adding new utility scripts to this directory:

1. Make them executable: `chmod +x script_name.sh`
2. Add usage documentation to this README
3. Include error handling and usage messages
4. Follow the existing script naming conventions
5. Add examples for common use cases
