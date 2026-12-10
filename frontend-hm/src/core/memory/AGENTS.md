# Memory queries

Successful mutations cancel the exact `["memory"]` query before caching their
response; older reads must not undo confirmed edits. Preserve failed mutations
and later refreshes. Regressions use real QueryClient hooks in
`tests/unit/core/memory/hooks.dom.test.tsx`.

Personal Settings uses the existing memory actions. The fact sheet verifies a
source using the existing thread reader before offering its link. Keep the
draft in the sheet on failure and keep these changes separate from synth memory.
