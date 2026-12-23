import type { ChannelProvider } from "./types";

export const isOn = (p: ChannelProvider) =>
  !p.withdrawn && p.configured && p.switched_on !== false;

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
