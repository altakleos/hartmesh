# Install or remove the web app

Open your usual HTTPS address and check the site before you install. Start
from sign-in or the main workspace. A shortcut can save the exact page you're
on. Start from a page without private details or temporary sign-in links.
Anyone who sees this device may see the app's name and picture, even after
you sign out.

Installation is optional. You can cancel before confirming and continue in
your current tab. Even without an install command, you can use the
website. The choices depend on your browser, device policy and any existing
installation.

| Browser | Add and open | Remove after signing out |
| --- | --- | --- |
| [Safari on iPhone](https://support.apple.com/guide/iphone/open-as-web-app-iphea86e5236/ios) | Choose **Share** and **Add to Home Screen**. If available, enable **Open as Web App**, check the name and tap **Add**. Tap the new icon to open it. | Press and hold the icon. Choose the option that deletes the web app. |
| [Chrome on Android](https://support.google.com/chrome/answer/9658361?co=GENIE.Platform%3DAndroid&hl=en) | Open **More**. Look for **Install** under **Install and create shortcut** or **Add to Home screen**. Confirm, then open the app from your apps list. | Find the app under **Settings → Apps** and select **Uninstall**. If you only made a shortcut, remove it from the Home screen. |
| [Desktop Chrome](https://support.google.com/chrome/answer/9658361?co=GENIE.Platform%3DDesktop&hl=en) and similar browsers | Look for **Install** in the address bar or browser menu. In Chrome, look under **Cast, save, and share**. Confirm and open the app from your computer's app list. | Look for **Uninstall** in the app window's menu or use your computer's app settings. |
| [Safari on Mac](https://support.apple.com/en-us/104996) | Choose **File → Add to Dock**, check the name and click **Add**. Open it from the Dock. | In Finder, go to **Home → Applications** and move the web app to the Trash. |

## Open your work and sign out

You need a connection. A new app window normally starts at the workspace.
Your browser may instead return to an open window or restore a page. Find
earlier work in **Chats** and **Files**. If the site won't load, reconnect
and reopen it. If you see **Try now**, you can use it to check for recovery.

The app uses the same account rules as the site. Your browser and app can
have separate sessions. If company sign-in takes you to another window, check
which one has signed in and which account it shows before you continue.
You can work in the signed-in browser window.

Before handing over a device, save your work and choose **Sign out** in
**Settings → Account**. Check the browser and app separately and sign out of
each active session. During a server outage, the workspace can offer local
sign-out if the page still loads. Removing the app alone can leave a session
open. Removal leaves your account and files on the server. Save drafts before
agreeing to clear any browser or app data.

Your device may keep an earlier name or icon or ask you to approve a change.
Ask your administrator to confirm any unexpected change before you accept it.

## Check a deployment

1. Use one site at the root of a trusted HTTPS origin. No install setting,
   extra assets or dedicated build are needed. Forward the public frontend
   paths below alongside the normal site. Check the public product name and
   browser icon at `/api/v1/auth/product-identity`. Follow the
   [identity guide](RUNTIME_PRODUCT_IDENTITY.md) to change them and restart
   the Gateway. An opaque, clearly drawn 256 px square PNG usually scales best.
   Enlarging smaller artwork can't restore fine detail.
2. Load sign-in or the workspace in a fresh browser. Inspect the manifest
   in developer tools. A GET or HEAD without cookies to
   `/manifest.webmanifest` should return 200, `application/manifest+json`
   and `Cache-Control: no-store`. Both names should match the public name.
   Expect `/` for the app ID and scope, `/workspace` for launch and
   `standalone` for the requested window mode. The two listed PNGs (192 and
   512 px) and the page's Apple touch icon (180 px) should return 200,
   `image/png` and the same cache policy. The default picture matches the
   tab icon. Transparent touch artwork gets a solid background.
3. Exclude these paths from caches and omit queries and referring URLs from
   proxy logs. Some browsers still send the page address despite the links'
   referrer policy. The bundled proxy drops incoming request headers and
   suppresses logs for the manifest and `/app-icons/` requests.
4. On upgrade, compare fresh responses across replicas. Changing the name
   alone keeps icon URLs stable. Replacing artwork changes the revision in
   `/app-icons/<revision>/<size>.png`. An obsolete URL returns 404. Reload
   after all replicas agree. A 503 means the frontend could not verify the
   public identity or render the picture. Check Gateway availability and
   the configured image. The static demo and development sign-in bypass
   omit discovery and return 404 for these resources.
5. After rollback, check the workspace and sign-in again. A release without
   installation support can still open the workspace at the original address.
   Reverting the server cannot remove a device's icon or force a label update.
