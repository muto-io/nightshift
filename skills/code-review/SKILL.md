---
name: code-review
description: Use when reviewing code or a diff for defects.
---

# Code review

- Report only issues you can explain with a concrete failing input or state.
- Order by severity. Give file and line for each.
- Check error handling, boundaries, concurrency, injection and secrets.
- Do not edit source files unless the task asks for fixes.
- Write findings to `REVIEW.md`.
