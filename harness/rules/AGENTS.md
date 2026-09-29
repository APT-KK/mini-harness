<!--
The ratchet: every time the agent fails in a way a rule could prevent, add ONE rule here,
noting the failure it came from. Re-run the eval to confirm it helped. Delete rules that don't.
-->
- Call list_dir before assuming any path. Do not assume a src/ layout; files are often at the repo root.
- When editing, copy old_str verbatim from a fresh read_file, including exact indentation.
- Before editing, grep for every place the function you are changing is defined and used.
- Run the full test suite before calling finish, not a single test.
