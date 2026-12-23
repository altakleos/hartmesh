# Chat apps in Settings

This directory draws the chat apps of Settings > Channels: `personal-app.tsx` for a
person's own accounts, `company-list.tsx` for the administrators' list. Telegram's own
page and set-up live in `../telegram/`.

`shared-apps.tsx` routes `chat_app=company`, `company/telegram`, `company/{app}/setup`
(`app-setup.tsx`) and `company/{app}/ready` (`app-ready.tsx`); the store turns every
other `company/...` address into the list. An installation with Telegram
alone has the same two pages, but keeps its Telegram section as the first page.
`LocalChannels` stays the page of apps that configuration decides.

- One list serves every app. `company-row.tsx` is the row, the switch and its question,
  driven by props; `company-app.tsx` adds the set-up of a shared app, and
  `telegram-details.tsx` the numbers of Telegram. Draw rows with `../settings/low-row.tsx`.
- A set-up's steps, links and texts come from the pack's `guide`, never from code.
  `key-checks.ts` repeats the server's check of pasted keys; change both together.
  A key stays in its uncontrolled field: never in the address, history or storage.
- `add-slack.tsx` stands before Slack's set-up. Without `shared_app` in the entry every page
  is as before (`slack-as-before.dom.test.tsx`); with it, `company/slack/own` has the steps
  for a company's own app. The server tells an outcome once: `slack-return.tsx` reads it into
  the query cache, the page takes it from there. Its question stays open on the server.
  While the provider's app is in use, `setup` is its details (`slack-details.tsx`). An act is
  done when the list read after it says so, also at "Cancel" after a lost answer. Compare
  workspaces by `id`. A lost line is told and marks nothing (`needsAdministrator`).
  Its questions have "Cancel" lowest (`cancelBelow`). A `ConfirmButton` ignores
  a pointer for the first half second: a double press confirms nothing.
- `send-message.tsx` copies and opens within one press: await nothing in between, or a
  browser blocks the new window.
- `FootBar` keeps content clear of itself; a page scrolls only after a refused save, and
  nothing moves under a press. A save under way is `useSavingApps`, not page state.
- Only `connected_count` makes an app part of the list, because the server sends it to
  administrators alone. `useTelegramSummary` asks nothing for anybody else.
- `isOn` in `core/channels/provider-state.ts` and `telegramSwitchOf` are the two readings of a switch.
  Provider off, switched off here and unknown are three answers; keep them apart.
- `change` resolves to whether the switch now stands where it was asked to. It re-reads
  first, because a lost answer can follow a stored change, and a refusal must show the
  true state.
- `switched_by` is an account id. Name it through `usePeople`, and leave the line out
  while it is unknown.
- A control that starts work keeps its place and its focus: `aria-disabled`, never
  `disabled`, on the pressed one. A closed question returns focus to the switch, and
  removed keys to the page title, whose row lost its link.
- An app that is off keeps its accounts, and Disconnect with them. Codes die with the
  switch: call `forget`, and stop polling when the code's status has no connection.
- An administrator is never told to ask an administrator.
- The menu lists no chat app. `../use-attention.ts` decides the red dot at the account name,
  its window and the Settings rows; read it there, never count again.
  `useFollowDirectory` keeps its re-reads out of the shared error these pages show.

`tests/unit/components/workspace/channels/` pins every sentence in both languages;
`tests/e2e/company-apps.spec.ts` pins the row's form, keyboard and focus.
