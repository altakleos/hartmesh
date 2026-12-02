export const connectionRefusalsEn = {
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
  "name-taken": "This cannot be done yet. Ask an administrator.",
  "name-takenForAdmin":
    'A connection added by address is named "{name}". Remove it under Add by address, or add it again under another name, then try again.',
} as const;

export const connectionRefusalsZh = {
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
  "name-taken": "暂时无法执行此操作。请联系管理员。",
  "name-takenForAdmin":
    "已有一个按地址添加的连接名为“{name}”。请在「按地址添加」中移除它，或换一个名称重新添加，然后重试。",
} as const;
