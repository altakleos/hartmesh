export const connectionRefusalsEn = {
  "service-off":
    "{service} is switched off for your company. Ask an administrator to switch it on.",
  "service-offForAdmin":
    "{service} is switched off. Switch it on under Services first.",
  "kind-not-offered":
    "{service} can only be connected for the company, by an administrator.",
  "kind-not-offeredForAdmin": "{service} cannot be connected this way.",
  "registration-refused":
    "{service} did not accept {product} right now, so nothing was connected. Ask an administrator.",
  "registration-refusedForAdmin":
    "{service} refused to register this installation, so nobody can connect it. Ask {provider} to fix this.",
  "state-invalid":
    "This sign-in could not be completed here, so nothing was changed. Try again.",
  "state-expired":
    "The sign-in took longer than 15 minutes, so it was stopped and nothing was connected. Press Connect again and finish within 15 minutes.",
  declined:
    "You did not allow {product} to use {service}, so nothing was connected. Press Connect again if you want to.",
  "service-refused":
    "{service} did not allow the connection, or its answer could not be trusted, so nothing was connected. Check that you signed in with your work account and try again. If it happens again, ask an administrator.",
  "service-refusedForAdmin":
    "{service} did not allow the connection, or its answer named another service than {service} and could not be trusted, so nothing was connected. Check that the account belongs to your company and that the setup of {service} is complete, then try again. If the answer named another service, tell {provider}.",
  "exchange-failed":
    "{service} did not finish the sign-in, so nothing was connected. Press Connect again.",
  "exchange-failedForAdmin":
    "{service} did not finish the sign-in, so nothing was connected. If it happens again, check the setup of {service} under Services.",
  unreachable:
    "{product} could not reach {service}, so nothing was changed. Try again in a few minutes.",
  "not-connected":
    "There is no {service} connection to change. The page now shows the current state.",
  "no-longer-offered":
    "{service} is not available here right now, so it cannot be connected. Ask an administrator.",
  "no-longer-offeredForAdmin":
    "{service} is not in this installation's list of services right now, so it cannot be connected. Ask {provider} to restore it.",
  "sign-in-stopped":
    "Signing in to {name} isn't available right now. Ask an administrator.",
  "sign-in-stoppedForAdmin":
    "Signing in to {name} isn't available right now. Ask {provider}, or use your own {vendor} app: under Services, open Details.",
  "private-account":
    "{name} was not connected. {account} is a private {vendor} account. Choose your work account, or ask an administrator to allow private ones.",
  "private-accountForAdmin":
    "{name} was not connected. {account} is a private {vendor} account. Choose a work account. Or allow private accounts: open Details at {name} under Services.",
  "service-unknown": "This service is not offered here. Reload the page.",
  "setup-needed":
    "{service} is not set up for your company right now, so it cannot be connected. Ask an administrator to set it up, then connect it again.",
  "setup-neededForAdmin":
    "{service} is not set up right now. Press Set up or Change setup beside it under Services.",
  "setup-neededSecretUnreadableForAdmin":
    "{service} cannot be connected right now: its setup on this installation cannot be read under the current setting that protects connections. Nothing needs to be set up again. Ask {provider} to restore that setting.",
  "not-administrator": "Only an administrator can do this.",
  "sign-in-unavailable":
    "Connecting services is not available right now. Ask an administrator.",
  "sign-in-unavailableForAdmin":
    "Connecting services is not available on this installation. Ask {provider} to fix this.",
  "sign-in-unreachable":
    "Signing in to {name} does not work right now, so nothing was changed. Try again in a few minutes.",
  "sign-in-unreachableForAdmin":
    "Signing in to {name} does not work right now, so nothing was changed. Try again in a few minutes. If it goes on, tell {provider}.",
  "name-taken": "This cannot be done yet. Ask an administrator.",
  "name-takenForAdmin":
    'A connection added by address is named "{name}". Remove it under Add by address, or add it again under another name, then try again.',
} as const;

/**
 * In place of the above where somebody signed in again and the connection
 * there was goes on working: nothing is missing, and no button says "Connect".
 * After a cancelled sign-in there is no reason to give.
 */
export const signInAgainRefusalsEn: Record<string, string> = {
  "registration-refused":
    "{service} did not accept {product} right now. Ask an administrator.",
  "registration-refusedForAdmin":
    "{service} refused to register this installation. Ask {provider} to fix this.",
  "state-invalid": "This sign-in could not be completed here. Sign in again.",
  "state-expired":
    "The sign-in took longer than 15 minutes, so it was stopped. Sign in again and finish within 15 minutes.",
  "service-refused":
    "{service} did not allow the sign-in, or its answer could not be trusted. Check that you used your work account and sign in again. If it happens again, ask an administrator.",
  "service-refusedForAdmin":
    "{service} did not allow the sign-in, or its answer named another service than {service} and could not be trusted. Check that the account belongs to your company and that the setup of {service} is complete, then sign in again. If the answer named another service, tell {provider}.",
  "exchange-failed": "{service} did not finish the sign-in. Sign in again.",
  "exchange-failedForAdmin":
    "{service} did not finish the sign-in. If it happens again, check the setup of {service} under Services.",
  unreachable:
    "{product} could not reach {service}. Try again in a few minutes.",
  "private-account":
    "{account} is a private {vendor} account. Choose your work account, or ask an administrator to allow private ones.",
  "private-accountForAdmin":
    "{account} is a private {vendor} account. Choose a work account. Or allow private accounts: open Details at {name} under Services.",
  "setup-needed":
    "{service} is not set up for your company right now. Ask an administrator to set it up, then sign in again.",
  "sign-in-unreachable":
    "Signing in to {name} does not work right now. Try again in a few minutes.",
  "sign-in-unreachableForAdmin":
    "Signing in to {name} does not work right now. Try again in a few minutes. If it goes on, tell {provider}.",
};
