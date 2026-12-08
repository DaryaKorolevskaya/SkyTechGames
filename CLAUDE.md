# CLAUDE.md

## Skills workflow

Skills live in `.claude/skills/`. Use them as follows:

- **Bugs, errors, failing tests, slow code**: use the `diagnosing-bugs` skill before changing any code. Reproduce first, then fix.
- **After finishing a feature or fix**: run the `code-review` skill against `main`. There is no issue tracker: take the spec from the task description in the chat. Do not ask to run `/setup-matt-pocock-skills`.
- **New module or changed module boundaries**: use the `codebase-design` skill and its vocabulary (module, interface, depth, seam, adapter).
- **Project terms and decisions**: keep `GLOSSARY.md` and `docs/adr/` up to date via the `domain-modeling` skill when a new term or a load-bearing decision appears.
- **Plans and designs**: before building something non-trivial, use the `grilling` skill to stress-test the plan with me.
- **Long sessions**: when the context is getting long, suggest running `/handoff`.
- **Architecture review**: only on request, via `/improve-codebase-architecture`.

## General rules

- Keep changes minimal and focused on the task; don't refactor unrelated code.
- Run the tests after changes and report the result.
