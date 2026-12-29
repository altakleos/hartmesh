# Model routing and failure reporting

The builder builds the subclass in both branches; DeerFlow's file and
tests keep DeerFlow's class. With no chain the lead agent's
`build_middlewares` names the row through the handler's
`ask(model_name)`. The subclass overrides only what the two loops call:
- Each failed call is read by `models/call_failures.read_failure`: status
  and code are matched against the signs in the called model provider's
  entry (`company_keys.held().providers`; with none held, the release's).
  With no sign, a 401 counts as a refused key and a 404 as a retired
  model. Around each attempt the handler names that provider in
  `call_failures.CALLED_PROVIDER` for the journal; the id stays in process.
- Signs are read from the error and its direct `__cause__` only, never
  from an error merely raised while handling another (`__context__`). An
  unsigned refusal is a 4xx DeerFlow reads as `auth`, `quota` or
  `generic`; a 200, a 5xx or a 4xx DeerFlow retries (408, 409, 425, 429:
  `call_failures.RETRIED_4XX`) read as `generic` stays DeerFlow's. A code
  counts only beside a status or a body (every SQLAlchemy error has its
  own `code`). Where both are read from, aiohttp responses included:
  `call_failures._status`, `_body`.
- The handler logs each failed call once: entry, HTTP status, code (keys
  removed, 64 characters at most) and the provider's own wording,
  without the call's key or a masked key. Silence alone (`silence_alone`,
  known by a type's name a pool's `TimeoutError` shares) adds the type
  and frames, here and in `log_failed_call`. An error with no status, body or silence is the code's
  own: its type, then its traceback as text with keys removed, never
  `exc_info`. If a provider's answer is anywhere the traceback would
  print, the line gives that answer's status and code and the frames
  alone (`call_failures.log_line_for`, `traceback_for`). DeerFlow's loop
  adds its own "LLM call failed after N attempt(s)" line per entry, whose
  traceback is the product's error's, free of provider text. It raises
  `ModelCallFailed` from `None`: no provider text, no link to the
  client's error, no caller's context. Its `status_code` and headers
  are the client's error's, for DeerFlow's retry and 429 waits;
  `failure` holds the handler's reading.
- The called entry is known by its model (`request.model is
  fallback.model`). A sign moves straight to the line's next entry and
  skips DeerFlow's retries. Context overflow allows one smaller request
  through the current route; if a stand-in still overflows, the next entry
  is asked. Other rejections (400, 413, 422) end the call
  only through an asked row's key at the row's listed provider
  (`call_failures.row_provider`: the one its model-list entry names,
  else, when no list names the row, its first key's), which calls that
  very model. Other entries' rejections, a different company's key
  joined by `same_as` included, even asked first, ask the next. An
  unsigned refusal ends the call, a stand-in's too. DeerFlow's retry
  reasons keep its attempts and waits. Switches emit nothing but `llm.stand_in`.
- Every failed message carries `error_reason` (one of `did_not_answer`,
  `limit_reached`, `key_refused`, `no_longer_offered`, `rejected_request`),
  `error_type` `model_failure`, and one sentence as content and
  `error_detail`: "No AI model can answer right now. Your message is kept
  here. Ask an administrator.", or "{model} did not accept this message.
  Change it, choose another model, or start a new chat." for the asked
  model's own rejection (chat apps end it "or send /new to start a new
  one"; `is_sentence` still reads the earlier "Change it and send it
  again.", which stored errors hold). A
  stand-in's rejection is told so only if each earlier place of the line
  rejected too, in the earliest's words; after any other failure or a
  place passed over (breaker open, run moved on), the first sentence, with
  the asked model's last own class or `did_not_answer` (`_Line`).
  `llm.error` keeps each call's class. A third constant,
  `TOO_LONG` ("This conversation is too long for {model} to go on. Start a
  new chat."), stays unused pending typed client support.
- `key_refused` and `limit_reached` set the run's `stop_reason` to
  `model_refused`. The title, summary, goal evaluator, follow-up
  suggestions, input polishing, drafting a goal from a chat, document
  summaries and skill security scan log a failed call's status and code
  (as above for silence) through `call_failures.log_failed_call`.
  DeerMem's `core/updater.py` does the same with its own `_log_failure`,
  as DeerMem imports nothing from the rest of `deerflow`. Pins:
  `tests/test_model_switch_sync_pins.py`; privacy:
  `tests/test_failed_model_call_privacy.py`.
