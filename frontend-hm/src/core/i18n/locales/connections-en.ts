import {
  connectionRefusalsEn,
  signInAgainRefusalsEn,
} from "./connection-refusals";

const companyActs =
  "Every synth whose owner switches it on acts as this account, also when nobody is watching.";

const heldBack =
  "Your {service} was not used for one step: it was set to “{choice}” for {name}.";

export const connectionsEn = {
  synth: {
    heading: "Your connections",
    intro:
      "Switch on one of your own connections to let {name} use it when you send a message, and only then. It acts as your account. Nobody else sees or changes your switches.",
    memory:
      "The other people in the conversation, now or later, see what your connections bring back. What {name} learns from it is treated like something you told it: it joins its memory, and {name} may use it with anyone it is shared with, now or later.",
    empty:
      "You have no connections of your own. Connect a service in Settings > Connections, then switch it on here.",
    switchLabel: "Let {name} use your {service}",
    removedNote:
      "Switches are removed when you lose access to {name}, when your account is turned off, or when you disconnect the service, and are not restored.",
    activeOwn: "your {service}",
    usedOwn: "Used your {service}",
    usedOther: "Used {person}'s {service}",
    otherNeedsReconnect:
      "{person}'s {service} needs reconnecting, so it was not used. Only {person} can reconnect it.",
    otherAskAdministrator:
      "{person}'s {service} needs reconnecting, so it was not used. An administrator must act first.",
    choice: {
      question: "What may it do with your {service}?",
      change: "Change what it may do",
      title: "{service} for {name}",
      counts: "It counts from your next message on.",
      changed:
        "This was changed in the meantime. You now see the current choice.",
      refused: {
        "not-switched-on":
          "{service} is switched off for {name}. Switch it on first.",
        "no-choice": "There is nothing to choose for {service} right now.",
      },
      /** Where the service has no words of its own any more. */
      limited: "Limited",
    },
    callRefused: {
      "held-back":
        "{person}'s {service} was not used for one step: {name} may not do that with it.",
      "not-granted":
        "{person}'s {service} was not used: it is switched off for {name}.",
      "not-requester":
        "{person}'s {service} was not used: {name} uses a person's own connection only when that person sends the message.",
      "account-off":
        "{person}'s {service} was not used: {person}'s account is turned off.",
      removed: "{person}'s {service} was not used: it was disconnected.",
      "switched-off":
        "{person}'s {service} was not used: an administrator switched {service} off for the company.",
      "no-longer-offered":
        "{person}'s {service} was not used: {service} is not available here right now.",
      busy: "{person}'s {service} was not used: it was being renewed and the wait ran out, so nothing was sent. Try again in a moment.",
      other:
        "{person}'s {service} did not give a result {name} could use. Check the service before trying again.",
    },
    ownCallRefused: {
      "held-back": heldBack,
      "not-granted":
        "Your {service} was not used: it is switched off for {name}.",
      "not-requester":
        "Your {service} was not used: {name} uses a person's own connection only when that person sends the message.",
      "account-off": "Your {service} was not used: your account is turned off.",
      removed: "Your {service} was not used: it was disconnected.",
      "switched-off":
        "Your {service} was not used: an administrator switched {service} off for the company.",
      "no-longer-offered":
        "Your {service} was not used: {service} is not available here right now.",
      busy: "Your {service} was not used: it was being renewed and the wait ran out, so nothing was sent. Try again in a moment.",
      other:
        "Your {service} did not give a result {name} could use. Check the service before trying again.",
    },
  },
  refusals: connectionRefusalsEn,
  againRefusals: signInAgainRefusalsEn,
  suggest: {
    line: "Suggested connecting {service}",
    title: "Connect {service}?",
    body: "{service} could help with this. Connect your own {service} account, then ask again.",
    notNow: "Not now",
    connected: "{service} is connected. Ask again to use it.",
    unavailable: "{service} cannot be connected right now.",
  },
  byAddress: {
    helpNoList:
      "Type the address of a service's MCP server and a token. Every person's chats can use what you add here.",
    reservedName:
      "This name is kept for a service of the list, or starts with my_. Choose another name.",
    heading: "Add by address",
    help: "For a service that is not in the list of services: type the address of its MCP server and a token. Every person's chats can use what you add here. For a service of the list, use Connect instead.",
  },
  limit: {
    company:
      "The company's {service} connection can use only part of what {service} offers.",
    personal:
      "Your {service} connection can use only part of what {service} offers.",
    sharedSynth:
      "In {name}, your {service} connection can use only part of what {service} offers.",
  },
  catalogue: {
    none: "This installation has no list of services yet, so there is nothing to switch on or connect here. Ask {provider} to add the services your company needs.",
    unreadable:
      "The list of services of this installation cannot be read, so no service of the list can be switched on or connected, and the connections already made are not used. They are kept. Ask {provider} to fix this.",
    noneToConnect: "No service is available to connect.",
  },
  state: {
    connected: "Connected",
    needsReconnect: "Needs reconnecting",
    switchedOff: "Switched off by an administrator",
    noLongerOffered: "Not available",
    needsReconnectHelp:
      "{service} stopped accepting this connection. Nothing uses it until you reconnect. Press Reconnect and sign in again.",
    serviceMovedHelp:
      "{service} changed where it is reached. Press Reconnect and sign in again.",
    clientReplacedHelp:
      "The setup of {service} on this installation was changed, so this connection must be made again. Press Reconnect and sign in again.",
    keyRefusedHelpForAdmin:
      "{service} no longer accepts the key. Press Reconnect and enter a new one.",
    secretUnreadableHelp:
      "{product} cannot read this connection on this installation right now, so nothing uses it. Ask an administrator.",
    secretUnreadableHelpForAdmin:
      "{product} cannot read this connection, because the setting that protects connections changed. If {provider} restores it, the connection works again without reconnecting; otherwise press Reconnect.",
    switchedOffHelp:
      "Nothing uses this connection while {service} is switched off. It works again when an administrator switches {service} on.",
    switchedOffHelpForAdmin:
      "Nothing uses this connection while {service} is switched off. Switch {service} on under Services to use it again.",
    noLongerOfferedHelpForAdmin:
      "{service} is not in this installation's list of services right now, so nothing uses this connection. It is kept, and works again when {provider} restores {service}. If {service} was withdrawn, disconnect it.",
    noLongerOfferedHelp:
      "{service} is not available here right now, so nothing uses this connection. It is kept. Ask an administrator.",
  },
  section: "Connections",
  page: {
    title: "Connections",
    description:
      "Connect the services you work with, so that {product} can use them for you in your chats, with your custom agents, and with each synth you switch them on for. You sign in at the service; you never type a password here.",
  },
  sheets: {
    done: "Done",
    details: "Details",
    add: "Add a connection",
    notConnected: "Not connected",
    opening: "Opening {service}…",
    useInSynth: "To let a synth use it, switch it on in that synth's settings.",
    forCompany: "For the company",
    switchedOn: "{n} of {m} switched on",
    noneSwitchedOn: "None switched on",
    connected: "{n} connected",
    none: "None",
  },
  connect: "Connect",
  connectHelp:
    "You will go to {service} to sign in and allow {product} to use your account. Then you come back here.",
  row: {
    connectedAs: "Connected as {account} since {date}",
    connectedOn: "Connected since {date}",
  },
  check: "Check",
  checking: "Checking…",
  checkOk: "It works.",
  checkProblem: {
    unreachable:
      "It does not work right now: {service} could not be reached. Try again in a few minutes.",
    timeout:
      "It does not work right now: {service} did not answer in time. Try again in a few minutes.",
    "not-mcp":
      "It does not work right now: {service} did not answer as expected. If this goes on, ask an administrator.",
    refused:
      "{service} answered, but refused to list what this account may do. Check the account's permissions at {service}.",
  },
  reconnect: "Reconnect",
  reconnectHelp:
    "You will go to {service} to sign in again. Everything that uses this connection keeps using it.",
  disconnect: {
    button: "Disconnect",
    title: "Disconnect {service}?",
    body: "{product} deletes this connection and stops using your {service} account in your chats, with your custom agents, and with each synth you switched it on for.",
    revokes: "{product} also asks {service} to cancel the access you gave it.",
    removeThere:
      "{service} keeps a record that you allowed {product}. To remove it there too, open your {service} account's settings for connected apps and remove {product}.",
    notConfirmed:
      "{service} is disconnected here, but {service} did not confirm that it cancelled the access. To be sure, remove {product} in your {service} account's settings for connected apps.",
    done: "{service} is disconnected.",
  },
  empty:
    "No services are switched on for your company yet. When an administrator switches one on, it appears here.",
  loadFailed:
    "Could not load your connections. Check your network and try again.",
  retry: "Try again",
  actionFailed: "That did not work, and nothing was changed. Try again.",
  unavailable: {
    notice:
      "Connecting services is not available right now. Ask an administrator.",
    kept: "Your connections are kept and work again when this is fixed.",
    noPublicHostForAdmin:
      "Your installation has no web address that services can send people back to, so nobody can connect or reconnect a service by signing in, and the setup of a service cannot be saved. Keys can still be entered and switches changed, and connections already made keep working.",
    noSecretForAdmin:
      "Your installation is missing the setting that protects connections, so nothing can be connected, keys cannot be entered, and the connections already made cannot be used. They are kept.",
    noDatabaseForAdmin:
      "Your installation does not keep its data in a database that connections can use, so nothing can be connected and no connection is used.",
  },
  /** What people read of their connections where the provider's app can be used. */
  signIn: {
    again: "Sign in again",
    workAccount: "Use a work account",
    works: "Works. Sign in again when it suits you",
    moved:
      "{name} has a new sign-in. Yours still works. Sign in again when it suits you; nothing else changes.",
    movedCompany:
      "{name} has a new sign-in. This connection still works. Sign in again with the company's account when it suits you; nothing else changes.",
    /** The old app was removed. */
    stops: "Stops soon. Sign in again",
    stopping:
      "The sign-in of {name} was changed. This connection stops within about an hour. Sign in again; nothing else changes.",
    stoppingCompany:
      "The sign-in of {name} was changed. This connection stops within about an hour. Sign in again with the company's account; nothing else changes.",
    state: {
      "app-unavailable": "Not available right now",
      "private-not-allowed": "Private accounts are not allowed",
    },
    kept: "{name} isn't available right now, so nothing uses this connection. It is kept. Ask an administrator.",
    keptForAdmin:
      "{name} isn't available right now, so nothing uses this connection. It is kept. Ask {provider}, or use your own {vendor} app: under Services, open Details.",
    private:
      "{account} is a private {vendor} account, and your company allows only work accounts. Nothing uses this connection. It is kept.",
    privateForAdmin:
      "{account} is a private {vendor} account, so nothing uses this connection. It is kept. To allow private accounts, open Details at {name} under Services.",
    /** Stands for an account whose name is not known. */
    account: "This",
    checkUnreachable:
      "It does not work right now. Nothing needs to be done: it works again by itself.",
    chat: {
      unavailable: "{name} isn't available right now. Ask an administrator.",
      unavailableForAdmin: "{name} isn't available right now. Ask {provider}.",
      private:
        "{account} is a private {vendor} account, and your company allows only work accounts.",
      privateOwn:
        "You can connect your work account in Settings > Connections.",
      privateForAdmin: "Connect a work account in Settings > Connections.",
      privateCompany: "Ask an administrator.",
    },
  },
  companyView: {
    heading: "Company connections",
    help: "Your company has connected these accounts. Your chats can use them too. An administrator manages them.",
    working: "Working",
    needsReconnect: "Needs reconnecting. Ask an administrator.",
  },
  admin: {
    yourHeading: "Your connections",
    yourHelp:
      "Your own accounts, used for you in your chats, with your custom agents, and with each synth you switch them on for.",
    yourEmpty:
      "No service is ready to connect yet. Switch one on under Services.",
  },
  company: {
    heading: "Company connections",
    help: "Accounts that belong to the company. Everyone's chats can use them, and so can each synth they are switched on for.",
    connect: "Connect for the company",
    connectedBy: "Connected by {person} on {date}.",
    empty:
      "No service that offers a company connection is switched on. Switch one on under Services.",
    warnTitle: "Connect {service} for the company?",
    warnEveryone:
      "Everyone in your company can then use this {service} account in their chats.",
    warnAgents: `${companyActs} Nothing asks anyone before it acts.`,
    warnAccount:
      "Sign in with an account that belongs to the company, not your personal one. The connection stays when you leave the company.",
    continue: "Continue to {service}",
    alsoOn:
      "This also switches {service} on here, so that people can connect their own account.",
    alsoOnCompanyOnly: "This also switches {service} on here.",
    switchMoved:
      "Whether {service} is switched on here has changed meanwhile. Read this again, then continue.",
    noneOffered: "No service here offers a company connection.",
    disconnectBody:
      "{product} deletes the company's {service} connection. Nobody's chats can use it any more.",
    disconnectAgents: "{count} shared synths lose it now.",
    disconnectAgentsOne: "1 shared synth loses it now.",
    choice: {
      connecting: "What may they do with it?",
      later:
        "With “{choice}”, {product} gives no chat, synth or task a way to do more with this account. You can change it later.",
      set: "It is set to “{choice}”.",
      stays: "It stays set to “{choice}”.",
      may: "What it may do: {choice}",
      title: "{service} for the company",
      question: "What may chats, synths and tasks do with it?",
      without:
        "It counts at once, for everything that uses this account, private synths too.",
      losing: "{count} shared synths can do more today and then no longer can.",
      losingOne: "1 shared synth can do more today and then no longer can.",
      with: "Everyone's chats can then do this, and so can synths whose owner chose it. It counts from the next message on.",
      synth: {
        question: "What may {name} do with it?",
        without: "It counts at once.",
        with: "It counts from the next message on.",
        limitForAdmin:
          "Not with the company's account. You can change that under Company connections.",
        limit:
          "Not with the company's account. An administrator can change that.",
      },
      named: "{service} (“{choice}”)",
      callHeldBack:
        "The company's {service} was not used for one step: it was set to “{choice}”.",
      callHeldBackBySynth:
        "The company's {service} was not used for one step: it was set to “{choice}” for {name}.",
    },
  },
  key: {
    enter: "Enter key",
    title: "Connect {service} for the company with a key",
    intro:
      "{service} does not offer sign-in for a company connection. Create a key in {service} and paste it here. It is stored encrypted and never shown again.",
    save: "Save and check",
    staysThere:
      "The key itself goes on working at {service}. If nothing else uses it, delete it in your company's {service} account.",
  },
  services: {
    heading: "Services",
    help: "People can connect a service only while it is switched on. Switching it off keeps every connection.",
    noneAvailable: "None available",
    nobody: "Nobody has connected yet",
    notSetUp: "Not set up",
    switchedOff: "Switched off",
    kept: "{n} kept",
    companyOnly: "For the company only",
    companyConnected: "connected",
    companyNotConnected: "not connected",
    setup: {
      unreadable:
        "The setup of {services} cannot be read on this installation, so nobody can connect them. Nothing needs to be set up again. Ask {provider} to restore the setting that protects connections.",
      "service-moved":
        "{vendor} changed where {services} are reached. Open Change setup, enter the client secret again and press Save.",
      needed: "Nobody can connect it until it is set up.",
      done: "Set up by {person} on {date}.",
      shared: "Shares its setup with {services}.",
      addressChangedNoStep:
        "The return address of this installation changed, so nobody can connect {services} until it is changed at {vendor} too. Enter the new return address as the app's redirect address at {vendor}, then open Change setup and press Save. You can leave the secret empty.",
      addressChanged:
        "The return address of this installation changed, so nobody can connect {services} until it is changed at {vendor} too. Enter the new return address at {vendor} where step {step} says, then open Change setup and press Save. You can leave the secret empty.",
      open: "Set up",
      change: "Change setup",
      doneByProvider: "Set up by your provider on {date}.",
    },
    unverified: "Not tested yet",
    switchLabel: "Switch {service} on for the company",
    switchedOnBy: "Switched on by {person} on {date}.",
    switchedOnByProvider: "Switched on by your provider on {date}.",
    offTitle: "Switch {service} off?",
    offBody:
      "Nobody can connect {service}, and every connection to it stops working at once, the company's and each person's. The connections are kept: switching {service} on again brings them back.",
    offNone: "Nobody can connect {service}.",
    offOne:
      "Nobody can connect {service}, and the one connection to it stops working at once. It is kept: switching {service} on again brings it back.",
    offSeveral:
      "Nobody can connect {service}, and all {n} connections to it stop working at once. They are kept: switching {service} on again brings them back.",
    off: "Switch off",
    switchingOff: "Switching off…",
  },
  /** The provider's app, as administrators see it under Services. */
  app: {
    ready: "Ready to use. People just sign in with {vendor}.",
    trouble: "Trouble signing in?",
    useOwn: "Use your own {vendor} app instead",
    back: "Back to the simple way",
    simpler: "There is a simpler way",
    simplerBody: "People just sign in with {vendor}.",
    everyoneStays: "Everyone stays connected.",
    switch: "Switch",
    switching: "Switching…",
    switched: "Done. People now just sign in with {vendor}.",
    useOld: "Use your old {vendor} app again",
    usingOld: "Done. People sign in with your own {vendor} app again.",
    oldUsers: "{n} connections still use your old {vendor} app.",
    oldUser: "1 connection still uses your old {vendor} app.",
    oldUnused: "Nobody uses your old {vendor} app any more.",
    remove: "Remove the old app",
    removeTitle: "Remove your old {vendor} app?",
    removeSeveral:
      "{n} connections still use it. They stop within about an hour, and each person signs in again.",
    removeOne:
      "1 connection still uses it. It stops within about an hour, and its person signs in again.",
    removeNone: "Nobody uses it any more.",
    /** Ends the question at "Remove setup", where the old app is in use. */
    removeThen: "After that, people just sign in with {vendor}.",
    removeConfirm: "Remove",
    removed: "Your old {vendor} app is removed.",
    rowState: {
      stopped: 'New sign-ins are stopped for now. Open "Details".',
      ended: 'Nobody can use it right now. Open "Details".',
    },
    state: {
      stopped:
        "New sign-ins are stopped for now. Whoever is connected stays connected. Ask {provider} when it comes back.",
      ended:
        "Not available right now. Every connection is kept. Ask {provider} when it comes back.",
    },
    private: "Private {vendor} accounts",
    privateOff: "Only work accounts can connect.",
    privateOn: "Any {vendor} account can connect.",
    privateTitle: "Allow only work accounts?",
    privateSeveral:
      "{n} private {vendor} accounts are connected. They stop working at once. They are kept: allowing private accounts again brings them back.",
    privateOne:
      "1 private {vendor} account is connected. It stops working at once. It is kept: allowing private accounts again brings it back.",
    privateConfirm: "Allow only work accounts",
    failed: "Could not save the change. Try again.",
    notAvailable:
      "Signing in to {vendor} isn't available right now. Ask {provider}.",
    backInUse:
      "People sign in with your own {vendor} app again, so it was not removed.",
  },
  setup: {
    introNoGuide:
      "This is done once for your company. {service} needs an app (an OAuth client) made in your company's own {vendor} account. When you make it, give it the return address below as its redirect address. Then paste the client ID and the client secret it gives you.",
    scopesNoGuide:
      "If {vendor} asks which permissions (scopes) the app needs, give it these: {scopes}",
    returnAddressHelpNoGuide:
      "Paste this exactly as the app's redirect address. It must match letter for letter.",
    linkNewTab: "{address} (opens in a new tab)",
    refused:
      "{vendor} no longer accepts the client saved for {services}, so nobody can connect or reconnect them. Make a new client at {vendor}, then open Change setup and save its ID and secret.",
    title: "Set up {services}",
    intro:
      "This is done once for your company. {service} needs an app made in your company's own {vendor} account. Follow these steps, then paste the two values it gives you.",
    returnAddress: "Return address",
    returnAddressHelp:
      "Paste this exactly where the steps say. It must match letter for letter.",
    copy: "Copy",
    clientId: "Client ID",
    clientSecret: "Client secret",
    secretHelp: "Stored encrypted. It is never shown again, here or anywhere.",
    secretSaved:
      "Leave this empty to keep the saved secret. A new client ID needs its secret.",
    secretNeeded:
      "Enter the client secret. A saved secret is kept only for the same client ID, and none can be used here.",
    save: "Save",
    saved: "Saved. People can now connect {services}.",
    remove: "Remove setup",
    removeTitle: "Remove the setup of {services}?",
    removeBody:
      "Nobody can connect {services} until they are set up again. Connections already made keep working until their access next renews; from then they need reconnecting, which works after a new setup.",
    wait: "A change at {vendor} can take a while to work. If connecting fails right after setup, try again later.",
  },
  return: {
    connected: "{service} is connected.",
    connectedAs: "{service} is connected as {account}.",
    reconnected:
      "{service} is connected again. Everything that used it works again.",
    askAgain: "Ask your question again to use it.",
    failed: "{service} was not connected.",
    still: "Nothing was changed. {name} is still connected.",
    serviceSaid: "{service} said: {detail}",
  },
  card: {
    reconnectTitle: "{service} needs reconnecting",
    reconnectOwn:
      "Your {service} connection stopped working, so it was not used. Reconnect it, then ask again.",
    reconnectCompany:
      "The company's {service} connection stopped working, so it was not used. Reconnect it, then ask again.",
    askAdmin:
      "The company's {service} connection stopped working, so it was not used. Ask an administrator to reconnect it in Settings > Connections.",
    done: "{service} is connected again. Ask again to use it.",
    gone: "This connection was changed or removed. Open Settings > Connections to see it now.",
  },
  call: {
    needsReconnectOwn:
      "{service} was not used: your {service} connection needs reconnecting. Reconnect it in {product} on the web, under Settings > Connections, then ask again.",
    askAdministrator:
      "{service} was not used: {product} cannot read your {service} connection right now. Ask an administrator. Reconnecting would not repair it; do not tell the person to reconnect it.",
    askAdministratorSetup:
      "{service} was not used: your {service} connection needs reconnecting, and an administrator must first set {service} up again for your company. Ask an administrator. Reconnecting now would not work; do not tell the person to reconnect it yet.",
    needsReconnectCompany:
      "{service} was not used: the company's {service} connection needs reconnecting. An administrator can reconnect it in {product} on the web, under Settings > Connections.",
    busy: "{service} was not used: the connection was being renewed and the wait ran out, so nothing was sent. Try again in a moment. The connection does not need reconnecting; do not tell the person to reconnect it.",
  },
  agent: {
    account: "Company account: {account}",
  },
  answers: {
    leftOutAskAdmin: "Ask an administrator if you need them.",
    blockedTitle: "Blocked at {vendor}",
    blockedBody:
      "Your company's {vendor} administrator does not let {product} do this, so nothing was done.",
    blockedAskAdmin: "Ask an administrator if you need it.",
    approvalsWindow:
      "What you chose to always allow at {vendor} is kept there for 90 days. To see it or take it back, open {address} and choose Permissions.",
    approvalsDisconnect:
      "What you chose to always allow stays at {vendor} until you remove it at {address}, or for 90 days.",
    companyActs,
    approvalsCompany:
      "{vendor} may ask whoever asked to approve an action first, such as sending mail, each time. When nobody is watching, such an action is not done.",
  },
  question: {
    loadFailed: "Could not load the service update.",
    waiting: "Waiting for {name} to answer {vendor}'s question.",
    title: "{vendor} asks you first",
    attribution:
      "{vendor} wrote what follows, and your answer goes to {vendor}.",
    more: "More choices",
    sending: "One moment…",
    allowedOnce: "You allowed it this once.",
    allowedAlways:
      "You allowed it, and chose “{choice}”. {vendor} will not ask you again for it.",
    declined: "You did not allow it, so nothing was done.",
    chose: "You chose “{choice}”.",
    heldBack,
    unsure:
      "It isn't known whether your answer reached {service}. Check there before you try again.",
    expired:
      "{vendor}'s question expired, so nothing was done. Ask again if you still want it.",
    companyMember:
      "This is the company's {service}, which everyone's chats use. Only an administrator can allow it always.",
    companyAdmin:
      "This is the company's {service}, which everyone's chats use. If you always allow it, {vendor} stops asking anyone whose chat uses it.",
  },
};
