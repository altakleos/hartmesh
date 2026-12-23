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

export const connectionRefusalsZh = {
  "service-off": "{service} 已对公司关闭。请联系管理员开启。",
  "service-offForAdmin": "{service} 已关闭。请先在「服务」中开启。",
  "kind-not-offered": "{service} 只能由管理员为公司连接。",
  "kind-not-offeredForAdmin": "{service} 不能以这种方式连接。",
  "registration-refused":
    "{service} 暂未接受 {product}，因此未建立连接。请联系管理员。",
  "registration-refusedForAdmin":
    "{service} 拒绝为当前系统注册，因此任何人都无法连接它。请联系 {provider} 修复此问题。",
  "state-invalid": "此次登录无法在此完成，未做任何更改。请重试。",
  "state-expired":
    "登录超过了 15 分钟，已被终止，未建立连接。请重新点击“连接”，并在 15 分钟内完成。",
  declined:
    "你没有允许 {product} 使用 {service}，因此未建立连接。如需连接，请重新点击“连接”。",
  "service-refused":
    "{service} 未允许此连接，或其响应无法信任，因此未建立连接。请确认你使用的是工作账号并重试。如果再次出现，请联系管理员。",
  "service-refusedForAdmin":
    "{service} 未允许此连接，或其响应标明的服务不是 {service} 而无法信任，因此未建立连接。请确认该账号属于公司，且 {service} 的设置已完成，然后重试。如果响应标明的是其他服务，请告知 {provider}。",
  "exchange-failed":
    "{service} 未能完成登录，因此未建立连接。请重新点击“连接”。",
  "exchange-failedForAdmin":
    "{service} 未能完成登录，因此未建立连接。如果再次出现，请在「服务」中检查 {service} 的设置。",
  unreachable:
    "{product} 无法访问 {service}，因此未做任何更改。请几分钟后重试。",
  "not-connected": "没有可更改的 {service} 连接。页面已显示当前状态。",
  "no-longer-offered":
    "此处目前无法使用 {service}，因此无法连接。请联系管理员。",
  "no-longer-offeredForAdmin":
    "此安装的服务列表目前没有 {service}，因此无法连接。请联系 {provider} 恢复该服务。",
  "sign-in-stopped": "目前无法登录 {name}。请联系管理员。",
  "sign-in-stoppedForAdmin":
    "目前无法登录 {name}。请联系 {provider}，或使用自己的 {vendor} 应用：在“服务”中打开“详情”。",
  "private-account":
    "未连接 {name}。{account} 是私人 {vendor} 账号。请选择你的工作账号，或请管理员允许私人账号。",
  "private-accountForAdmin":
    "未连接 {name}。{account} 是私人 {vendor} 账号。请选择工作账号，或允许私人账号：在“服务”中打开 {name} 的“详情”。",
  "service-unknown": "此处不提供该服务。请刷新页面。",
  "setup-needed":
    "公司目前未完成 {service} 的设置，因此无法连接。请联系管理员完成设置，然后重新连接。",
  "setup-neededForAdmin":
    "{service} 目前未完成设置。请在「服务」中点击它旁边的“设置”或“更改设置”。",
  "setup-neededSecretUnreadableForAdmin":
    "目前无法连接 {service}：在当前保护连接的设置下，无法读取它在本系统的设置信息。无需重新设置。请联系 {provider} 恢复该设置。",
  "not-administrator": "只有管理员可以执行此操作。",
  "sign-in-unavailable": "目前无法连接服务。请联系管理员。",
  "sign-in-unavailableForAdmin":
    "当前系统无法连接服务。请联系 {provider} 修复此问题。",
  "sign-in-unreachable":
    "目前无法登录 {name}，因此未做任何更改。请几分钟后重试。",
  "sign-in-unreachableForAdmin":
    "目前无法登录 {name}，因此未做任何更改。请几分钟后重试。如果问题持续，请告知 {provider}。",
  "name-taken": "暂时无法执行此操作。请联系管理员。",
  "name-takenForAdmin":
    "已有一个按地址添加的连接名为“{name}”。请在「按地址添加」中移除它，或换一个名称重新添加，然后重试。",
} as const;

export const signInAgainRefusalsZh: typeof signInAgainRefusalsEn = {
  "registration-refused": "{service} 暂未接受 {product}。请联系管理员。",
  "registration-refusedForAdmin":
    "{service} 拒绝为当前系统注册。请联系 {provider} 修复此问题。",
  "state-invalid": "此次登录无法在此完成。请重新登录。",
  "state-expired":
    "登录超过了 15 分钟，已被终止。请重新登录，并在 15 分钟内完成。",
  "service-refused":
    "{service} 未允许此次登录，或其响应无法信任。请确认你使用的是工作账号并重新登录。如果再次出现，请联系管理员。",
  "service-refusedForAdmin":
    "{service} 未允许此次登录，或其响应标明的服务不是 {service} 而无法信任。请确认该账号属于公司，且 {service} 的设置已完成，然后重新登录。如果响应标明的是其他服务，请告知 {provider}。",
  "exchange-failed": "{service} 未能完成登录。请重新登录。",
  "exchange-failedForAdmin":
    "{service} 未能完成登录。如果再次出现，请在「服务」中检查 {service} 的设置。",
  unreachable: "{product} 无法访问 {service}。请几分钟后重试。",
  "private-account":
    "{account} 是私人 {vendor} 账号。请选择你的工作账号，或请管理员允许私人账号。",
  "private-accountForAdmin":
    "{account} 是私人 {vendor} 账号。请选择工作账号，或允许私人账号：在“服务”中打开 {name} 的“详情”。",
  "setup-needed":
    "公司目前未完成 {service} 的设置。请联系管理员完成设置，然后重新登录。",
  "sign-in-unreachable": "目前无法登录 {name}。请几分钟后重试。",
  "sign-in-unreachableForAdmin":
    "目前无法登录 {name}。请几分钟后重试。如果问题持续，请告知 {provider}。",
};
