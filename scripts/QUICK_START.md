# Quick Start: Creating GitHub Issues from Markdown

## TL;DR

```bash
# Create an issue
./scripts/create_issue_from_md.sh docs/my_issue.md

# Create and close an already-fixed issue
./scripts/create_issue_from_md.sh docs/my_issue.md --close

# Preview without creating
./scripts/create_issue_from_md.sh docs/my_issue.md --dry-run
```

## Step-by-Step Guide

### 1. Create Your Issue Document

Copy the template:
```bash
cp scripts/issue_template.md docs/my_issue_name.md
```

Edit `docs/my_issue_name.md` with your content:

```markdown
# Issue: Short Descriptive Title

## Issue Type
🐛 Bug Fix
<!-- or ✨ Enhancement or 📝 Documentation -->

## Priority
🔴 High – P1
<!-- or 🟠 Medium (P2) or 🟡 Low (P3) -->

## Component
`path/to/file.py`

---

## Summary
Brief description of the issue

[... rest of your content ...]

---

## Resolution
- **Status**: ✅ Fixed
- **Branch**: `fix/my-branch`
- **Commit**: abc1234
```

### 2. Run the Script

**For a new issue (leave it open):**
```bash
./scripts/create_issue_from_md.sh docs/my_issue_name.md
```

**For documenting an already-fixed issue:**
```bash
./scripts/create_issue_from_md.sh docs/my_issue_name.md --close
```

**To preview first:**
```bash
./scripts/create_issue_from_md.sh docs/my_issue_name.md --dry-run
```

### 3. Result

You'll see output like:
```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
GitHub Issue Creation
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Title:    Your Issue Title
Labels:   bug,priority:p1
Source:   docs/my_issue_name.md
Resolved: true
Action:   Create and auto-close

Creating issue...
✓ Issue created: https://github.com/.../issues/21

Auto-closing resolved issue...
✓ Issue closed

Done!
```

## Label Detection Cheat Sheet

The script automatically detects labels from your markdown:

| Markdown Content | GitHub Label |
|-----------------|--------------|
| 🐛 Bug Fix | `bug` |
| ✨ Enhancement | `enhancement` |
| 📝 Documentation | `documentation` |
| 🔴 High / P1 | `priority:p1` |
| 🟠 Medium / P2 | `priority:p2` |
| ✅ Fixed | Can auto-close |

## Real Example

Using the penetration filter bug fix:

```bash
./scripts/create_issue_from_md.sh docs/git_issue_combined_penetration_fix.md --close
```

Result: https://github.com/comcast-RdkOpsTools/ATA_Workspace/issues/20

## Common Workflows

**Documenting a bug you just fixed:**
1. Create markdown in `docs/git_issue_*.md`
2. Include all details: root cause, solution, tests
3. Mark status as `✅ Fixed`
4. Run with `--close` flag

**Planning new work:**
1. Create markdown describing the issue
2. Mark status as `⏳ In Progress` or remove Resolution section
3. Run without `--close` flag
4. Issue stays open for tracking

**Team communication:**
1. Document issues as markdown for review
2. Use `--dry-run` to preview
3. Team reviews the document
4. Create issue when approved

## Troubleshooting

**No labels detected:**
- Make sure you include the emoji indicators
- Check that Issue Type and Priority sections exist

**Title not extracted:**
- First line must be: `# Issue: Title` or `# Title`
- Must use a single `#` (H1 heading)

**Auto-close not working:**
- Status must show `✅ Fixed`
- Must use the `--close` flag

**Permission errors:**
- Authenticate: `gh auth login`
- Check repo permissions: `gh repo view`

## More Info

See `scripts/README.md` for complete documentation.
