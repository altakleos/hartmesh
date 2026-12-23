import type { ChannelProvider } from "./types";

export const isOn = (p: ChannelProvider) =>
  !p.withdrawn && p.configured && p.switched_on !== false;

/**
 * On, not running, and an administrator can do something about it. Of the
 * provider's app that is so once it is removed or ended, not for a lost line.
 */
export const needsAdministrator = (p: ChannelProvider) =>
  isOn(p) &&
  !p.running &&
  (p.shared_app?.in_use !== "provider" ||
    !!p.shared_app.removed ||
    p.shared_app.state === "ended");

export function providerCanConnect(provider: ChannelProvider): boolean {
  return (
    provider.personal_binding_enabled !== false &&
    !provider.unavailable_reason &&
    (provider.connectable ?? (provider.enabled && provider.configured)) &&
    provider.connection_status !== "connected"
  );
}

export function providerNeedsRuntimeConfig(provider: ChannelProvider): boolean {
  return (
    provider.enabled &&
    !provider.configured &&
    (provider.credential_fields?.length ?? 0) > 0
  );
}

export function providerCanEditRuntimeConfig(
  provider: ChannelProvider,
): boolean {
  return provider.enabled && (provider.credential_fields?.length ?? 0) > 0;
}

// Older gateways omit the mode. Only WeChat owns the pairing endpoints.
export function providerUsesWechatQr(provider: ChannelProvider): boolean {
  return (
    provider.provider === "wechat" &&
    (provider.setup_mode === undefined || provider.setup_mode === "wechat_qr")
  );
}
