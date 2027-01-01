# Review a service's tool instructions

Use a dedicated provider test installation with synthetic accounts and data.
Use a private terminal without recording or screen sharing. Treat terminal history,
clipboard contents and candidate files as operator data. Never enable verification
or perform these steps at a customer. Examine all returned fields for private
material before approving anything. A service can embed arbitrary data in help,
schemas and examples. No automatic check can recognize all such data.

## Inspect one connection

1. Install the intended pack and restart the test Gateway. Enable verification
   with `HARTMESH_CONNECTION_VERIFY=on` as in the [Compose guide](../../deploy/compose/README.md).
   Run `cn pack` and resolve review faults. Use `cn enable sample-mail` for the
   example service. Sign in to your own test account and connect the service in
   **Settings → Connections**. Check it there first.
2. Run the interactive form of the Connections command below. The usual
   `cn` shell function disables the terminal with `-T`. Keep the terminal
   attached for this command. Substitute the catalogue service ID and choose
   `personal` for your own connection or `company` for the test installation's
   company connection. A company check requires a current administrator session.
   The command accepts no account identifier.

   ```sh
   hm exec --user 1000 gateway sh -c 'cd /app/backend && PYTHONPATH=. uv run --no-sync python -m app.connections.cli review sample-mail personal'
   ```

3. At the hidden session prompt, supply only the value of your own test
   installation's `access_token` browser cookie from the browser's storage
   inspector. It is a bearer credential. Keep it out of arguments, environment
   variables and files. Clear the clipboard and sign out after the review.
   A host login alone is insufficient.
4. Check the service, scope and destination. The command uses the same fresh
   authorized listing as **Check**. It invokes no listed tool. A renewal or
   repair can update the connection as in **Check**. If the connection changes,
   start again. The review shows only definitions available within that
   connection's limits. Absence from this listing preserves every approval.
5. Read each original definition, including unexpected fields. Treat every
   quoted string as untrusted data. JSON escapes show invisible characters.
   For multiple reviews, pick a baseline by number or press Enter for the
   selected wording version, falling back to the last approved entry. The
   display labels additions, unchanged versions, wording alone and structural
   changes. A path is an array of field names. `+` adds a value, `-` removes
   it and `~` shows the old and new values. Changed arrays appear in full.
6. Nothing starts selected. At each tool press Enter to skip, type `approve`
   to keep this version and the current wording policy, or type `use` to
   approve and choose this version for **Use approved wording**. The default
   policy is **Review changes**. Type `withdraw` to remove the inspected
   baseline version. Withdrawing the selected wording clears that selection.
   Type `cancel` to abandon the review.
7. Check the final list of tool names, version hashes, actions and resulting
   wording choices. Enter the displayed code once to save them together.
   Anything else cancels. Confirmation repeats the authorized listing and
   checks the account, connection and installed catalogue again. A changed
   listing or failed check requires a new review. No selection writes nothing.

## Check the separate candidate

The command reports the path of one complete candidate companion in a fresh
private directory inside the test Gateway. Its JSON output carries no tool
definitions. It never replaces a file or activates a pack. The service file
and listing each have a 4 MiB compact JSON limit. Each definition is limited
to 256 KiB and each tool's rendered differences to 4 MiB. An incomplete,
ambiguous or excessive review is refused without truncation.

Copy the installed pack to a **new**, private staging directory on the host.
For example, from the operator directory with the deployment's `hm` function
available, use the actual reported path in place of the example below.
Stage the files as UID 1000 and keep the working copy private. If you copy
as root, give UID 1000 ownership of the new directory and file before checking. Use an exclusive working
directory per operator. Stop if the installed pack or another candidate
changed while you were reviewing.

```sh
umask 077
mkdir product.next &&
  cp -a product/. product.next/ &&
  mkdir -p product.next/connections/tool-reviews &&
  hm cp gateway:/tmp/provider-review-EXAMPLE/sample-mail.json product.next/connections/tool-reviews/sample-mail.json &&
  cn pack --candidate /srv/hartmesh/operator/product.next
```

Review the [companion format](TOOL_REVIEWS.md) before changing an earlier
selection or explicitly withdrawing a missing tool's version in the staged
file. The interactive command offers withdrawal only for a baseline you
inspected beside a listed tool. Check withdrawals separately
from missing tools. Run the [offline comparison](../../deploy/compose/README.md)
with `--previous` and repeat the candidate check after any edits. Resolve
faults before deploying. Follow the normal pack deployment and restart
procedure. Keep the old pack for rollback and restart after restoring it.
Remove the temporary candidate from the test Gateway after transfer.

Approving wording grants no authority. [Operation descriptions](TOOL_DESCRIPTIONS.md)
classify calls and describe which results a provider trusts independently.
A service can change its behaviour without changing its instructions.
