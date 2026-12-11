Implement the following from the specs: $ARGUMENTS

Process:
1. Read CLAUDE.md and every spec in /specs that governs this work. Quote the spec sections you are implementing.
2. If anything in the spec is ambiguous or seems wrong against the actual data, STOP and tell me before writing code. Propose the spec change.
3. Write the code and the tests for it (every rule gets an assertion).
4. Run `python -m pytest` (and `python -m evals` if the agent or prompt changed). Show the results.
5. Finish with: files changed, spec sections covered, any deviations from the spec and why, and a suggested one-line commit message.
Keep it inside the 60-minute timebox: the narrowest correct slice first.
