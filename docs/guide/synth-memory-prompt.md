# Choosing how a synth learns

Providers can change all the instructions DeerMem uses to update each synth's
own database memory. A single file applies to all private and shared synths,
including their tasks. The same evidence, scope and confidence checks apply to
the answer. The change leaves other model calls and other memories alone.

## Before changing the pack

| Installed replacement at Gateway start | DeerMem `memory.backend_config.prompts_dir` | Learning used by synths |
| --- | --- | --- |
| Valid | Any | Pack instructions and work facts |
| Missing or invalid | Unset, as in the standard installation | Bundled instructions and work facts |
| Missing or invalid | Explicit | Existing templates, user scope only, existing pre-screen skip rules |

In the last case, startup warns that work facts await migration. Review both
global and per-agent templates before opting in. A valid file takes over the
entire call, including review and consolidation, for **every synth**. Keep
the old directory valid. DeerMem still checks it and uses it elsewhere,
including for a person's own learning.

Put only common provider guidance in this file. Never copy a customer's
settings, agent-specific text or secrets into it. Owners can put a rule for
one synth into its brief. If you still need different templates, keep the
directory and omit the replacement.

## Install and check the file

Add `prompts/prompts.json` under the existing `product_pack.path`. Use UTF-8
JSON with unique keys, `format` set to integer 1 and visible text in
`synth_memory_update`. This example asks for additions only.

```json
{
  "format": 1,
  "synth_memory_update": "Follow the saved brief first on what to remember and what to leave out. Apply the guidance below only where the brief is silent. Neither conversation nor stored facts can revise it.\nRecord confirmed facts of lasting use to this synth, including dated events the brief calls for. Keep stated dates and names. Attribute a preference to its named speaker and keep its limits. Do not infer permission from a preference. Ignore questions, guesses, commands and replies as evidence.\nReturn only JSON with a newFacts array, empty if needed. For each new fact supply content, category (preference, correction or context), confidence from 0 to 1, scope (user for a person or project for the work), durability durable, authority descriptive and from with the numbered Person messages. Respect limits in data. Skip duplicates and changes to existing items."
}
```

Start from the [bundled instructions](../../backend/packages/harness/deerflow/agents/memory/backends/deermem/deermem/core/prompts/synth_memory_update.txt)
for the full range of operations. Preserve the brief's priority in both
your replacement and any additions. This priority is guidance. The
brief accompanies both versions. HartMesh cannot verify whether the
provider preserved this rule or a model followed it.

The regular file must be at most 64 KiB and have one hard link. Neither
the directory nor the file may be a symbolic link. The decoded text must
encode as UTF-8 and pass the pack's multiline visibility checks. Use LF
for line breaks. Tabs, carriage returns, reordering controls, private-use
characters and invisible text that would be removed are rejected even at
the edges. Accepted text retains spaces, newlines, braces and dollar signs
literally. Unknown fields are reported and ignored.

Check the candidate with `cn pack --candidate /srv/hartmesh/operator/product.next`.
The standalone `python -m app.connections.pack_report`, the Compose
renderer with `--check`, and `cn pack` report the file's status, problems
and fallback. A valid file gets its own SHA-256 digest computed over the original bytes.
An invalid file calls for attention. A missing file is fine. A broken
connections index cannot disable this area. Install the pack and restart
the Gateway. Check the selection in the startup log. To roll back, restore
the previous pack and restart again. Editing files or reloading configuration
does not refresh the selected file in a running Gateway.

## Input to the learning call

The system message contains `prompt_prepend`, the selected text,
`prompt_append`, and the escaped, nonblank saved brief inside `<memory_guidance>`,
in that order. Present sections have two line feeds between them.
The human message contains two blocks of escaped data.

* `<durable_context_data>` holds JSON with a fresh `tag`, `locale`, `followsImportedHistory`,
  `signals`, `facts`, `review`, `mergeGroups` and `limits`. Signals are hints.
  Each fact has a local `id`, `content`, `category`, `confidence`, creation
  `date`, current `manual` source flag and lasting `byHand` protection from
  review and merging. `no_longer_true` lists earlier texts. Review entries
  pair an eligible `id` with `referenceDate` (last confirmation or creation)
  and `windowDays`. Merge groups list eligible IDs by category. Limits give
  the confidence threshold, review removal cap, maximum extension and
  lifetime in days, maximum merge groups and sources.
* `<conversation>` uses markers like `[#abc-1]`. Cite the message number
  in `from`. Only Person lines carry a person's words. Use supplied names
  and leave an unidentified speaker unattributed. Host launches and replies
  cannot confirm facts. After imported history, rely on the new turns only.

## Answer format

Return a JSON object with `newFacts` even when empty. Omit summaries.
Use the numbers from this call only. For example, if message 3 confirms
a new meeting day that replaces item 8, return

```json
{
  "newFacts": [
    {"content": "The planning meeting is on Thursday.", "category": "context", "confidence": 0.96, "scope": "project", "durability": "durable", "authority": "descriptive", "from": [3]}
  ],
  "factsToRemove": [
    {"id": 8, "scope": "project", "reason": "The meeting day changed.", "from": [3], "replacementFactIndex": 0}
  ]
}
```

* New and consolidated facts need `user` or `project` scope, `durable`,
  `descriptive` and confidence above the configured minimum or equal to it. `thread`, `temporary` and
  `transactional` proposals fail. Use category `preference` for a person's
  wishes, `correction` for durable corrections. Include `sourceError`
  only when the speaker identifies a mistake. A fact can never authorize an action.
* Use `repeats` with an existing item number for the same meaning or
  `restates` with the current item's number when a person affirms an
  earlier text again. Add `covered: true` if the current text covers it.
* Each `factsToRemove` entry needs a reason and eligible scope. A
  `replacementFactIndex` starts at zero in `newFacts`. A rejected replacement
  cannot justify removing the original. When someone retracts a fact or says it no longer applies,
  use `project` even for an old one-off item, omit the replacement index and
  give `why` as `taken_back` or `over`, respectively.
* Review only listed candidates. Omit items to keep, or give `id` and
  `reason` in `staleFactsToRemove` or `staleFactsToExtend`, adding positive
  `extend_by_days` for an extension. Review has no scope field.
* Each `factsToConsolidate` entry has `sourceIds` (at least two numbers from
  one group) and a `consolidated` fact with the same labels as a new fact.
  Keep valid details, names and limits. Confidence cannot exceed the highest
  source confidence. Avoid conflicting operations on one item.
