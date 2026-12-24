"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState, type SubmitEvent } from "react";
import { flushSync } from "react-dom";

import { AuthPage } from "@/components/auth/auth-page";
import { RememberSessionOption } from "@/components/auth/remember-session-option";
import { SignInNotice } from "@/components/auth/sign-in-notice";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { GatewayOfflineBanner } from "@/components/workspace/gateway-offline-banner";
import { useAuth } from "@/core/auth/AuthProvider";
import { resolveAuthNextPath } from "@/core/auth/next-path";
import {
  loadRememberLoginPreference,
  saveRememberLoginPreference,
} from "@/core/auth/remember-login";
import {
  canCreateRegularAccount,
  fetchSetupStatus,
  isSignOnOnly,
  type SetupStatusResponse,
} from "@/core/auth/setup";
import {
  loadSignInProviders,
  type SignInProvider,
} from "@/core/auth/sign-in-providers";
import { parseAuthError } from "@/core/auth/types";
import { useI18n } from "@/core/i18n/hooks";

const refusalCodes = {
  account_disabled: "accessOff",
  sso_access_off: "accessOff",
  sso_no_access: "noAccess",
  sso_wrong_account: "wrongAccount",
  no_seats_left: "noSeats",
  sso_email_unusable: "emailUnusable",
  sso_email_taken: "emailTaken",
  sso_account_exists: "emailTaken",
  sso_not_allowed: "companyAccountDenied",
} as const;

type Refusal =
  | (typeof refusalCodes)[keyof typeof refusalCodes]
  | "failed"
  | "newLink"
  | "invalidCredentials"
  | "tooManyTries"
  | "passwordsUnavailable"
  | "noSignInOffered";

function companyRefusal(code: string | null): Refusal | null {
  if (!code) return null;
  if (code === "new_link") return "newLink";
  return Object.hasOwn(refusalCodes, code)
    ? refusalCodes[code as keyof typeof refusalCodes]
    : "failed";
}

export default function LoginPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { isAuthenticated } = useAuth();
  const { t } = useI18n();
  const copy = t.login;

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [rememberMe, setRememberMe] = useState(true);
  const [showPassword, setShowPassword] = useState(false);
  const [attempted, setAttempted] = useState(false);
  const [isLogin, setIsLogin] = useState(true);
  const [providers, setProviders] = useState<SignInProvider[] | null>(null);
  const [setupStatus, setSetupStatus] = useState<
    SetupStatusResponse | "unavailable" | null
  >(null);
  const [refusal, setRefusal] = useState<Refusal | null>(() =>
    companyRefusal(searchParams.get("error")),
  );
  const [registrationError, setRegistrationError] = useState("");
  const [signedOut, setSignedOut] = useState(false);
  const [opening, setOpening] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const submitting = useRef(false);
  const openingProvider = useRef(false);
  /** Asks an administrator already, or names a link that another one would end. */
  const saysWhatToDo = (key: Refusal | null) =>
    key !== null &&
    (Object.values(refusalCodes).includes(
      key as (typeof refusalCodes)[keyof typeof refusalCodes],
    ) ||
      key === "newLink" ||
      key === "noSignInOffered");
  const emailInput = useRef<HTMLInputElement>(null);
  const passwordInput = useRef<HTMLInputElement>(null);

  const redirectPath = resolveAuthNextPath(searchParams.get("next"));
  const knownStatus = setupStatus === "unavailable" ? null : setupStatus;
  const availability = { checked: knownStatus !== null, status: knownStatus };
  const regularSignupAllowed = canCreateRegularAccount(availability);
  const signOnOnly = isSignOnOnly(availability);
  const systemNeedsAdminSetup =
    !signOnOnly && knownStatus?.needs_setup === true;

  useEffect(() => {
    if (isAuthenticated) router.push(redirectPath);
  }, [isAuthenticated, redirectPath, router]);

  useEffect(() => {
    const preference = loadRememberLoginPreference();
    setRememberMe(preference.rememberMe);
    if (preference.email) setEmail(preference.email);
  }, []);

  useEffect(() => {
    if (!knownStatus || searchParams.get("signed_out") !== "1") return;
    setSignedOut(true);
    const url = new URL(window.location.href);
    url.searchParams.delete("signed_out");
    window.history.replaceState(null, "", url);
  }, [knownStatus, searchParams]);

  useEffect(() => {
    const controller = new AbortController();
    void fetchSetupStatus(controller.signal)
      .then((status) => {
        if (!controller.signal.aborted) setSetupStatus(status);
      })
      .catch(() => {
        if (!controller.signal.aborted) setSetupStatus("unavailable");
      });
    return () => controller.abort();
  }, []);

  const checkingProviders = setupStatus !== "unavailable";
  useEffect(() => {
    if (!checkingProviders) return;
    let cancelled = false;
    void loadSignInProviders()
      .then((choices) => {
        if (!cancelled) setProviders(choices);
      })
      .catch(() => {
        if (!cancelled) setProviders([]);
      });
    return () => {
      cancelled = true;
    };
  }, [checkingProviders]);

  const handleSubmit = async (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting.current || openingProvider.current) return;
    setRefusal(null);
    setRegistrationError("");
    setSignedOut(false);
    setAttempted(true);
    if (!email.trim() || !password) {
      const firstEmpty = email.trim() ? passwordInput : emailInput;
      firstEmpty.current?.focus();
      return;
    }
    if (!event.currentTarget.reportValidity()) return;
    if (!isLogin && !regularSignupAllowed) {
      setRegistrationError(copy.adminSetupRequiredDescription);
      return;
    }

    submitting.current = true;
    setLoading(true);
    try {
      const endpoint = isLogin
        ? "/api/v1/auth/login/local"
        : "/api/v1/auth/register";
      const body = isLogin
        ? new URLSearchParams({
            password,
            remember_me: String(rememberMe),
            username: email,
          })
        : JSON.stringify({ email, password, remember_me: rememberMe });
      const response = await fetch(endpoint, {
        method: "POST",
        headers: {
          "Content-Type": isLogin
            ? "application/x-www-form-urlencoded"
            : "application/json",
        },
        body,
        credentials: "include",
      });

      if (!response.ok) {
        if (!isLogin) {
          const error = parseAuthError(await response.json());
          setRegistrationError(
            error.code === "no_seats_left" ? t.auth.noSeats : error.message,
          );
        } else if (response.status === 429) {
          setRefusal("tooManyTries");
        } else if (response.status === 503) {
          setRefusal("passwordsUnavailable");
        } else {
          const code =
            response.status === 401
              ? parseAuthError(await response.json()).code
              : null;
          if (code === "invalid_credentials") {
            setRefusal("invalidCredentials");
            setAttempted(false);
            setPassword("");
            passwordInput.current?.focus();
          } else {
            setRefusal(code === "account_disabled" ? "accessOff" : "failed");
          }
        }
        return;
      }

      saveRememberLoginPreference({ email, rememberMe });
      window.location.replace(redirectPath);
    } catch {
      if (isLogin) setRefusal("failed");
      else setRegistrationError(copy.networkError);
    } finally {
      submitting.current = false;
      setLoading(false);
    }
  };

  if (setupStatus === "unavailable") {
    return (
      <GatewayOfflineBanner
        gatewayUnavailable
        wholePage
        onSignInAvailable={setSetupStatus}
      />
    );
  }

  const linksOffered = knownStatus?.password_links === true;
  const currentRefusal =
    signOnOnly && providers?.length === 0
      ? "noSignInOffered"
      : refusal === "newLink" && !linksOffered
        ? "failed"
        : refusal;

  const missingEmail = attempted && !email.trim();
  const missingPassword = attempted && !password;
  const title = isLogin ? copy.signInTitle : copy.createAccountTitle;
  if (!knownStatus || (signOnOnly && providers === null)) {
    return (
      <AuthPage title={title}>
        <p role="status">{t.common.loading}</p>
      </AuthPage>
    );
  }

  return (
    <AuthPage title={title}>
      {systemNeedsAdminSetup && (
        <div className="border-primary border-l-2 ps-3 text-sm">
          <p className="font-medium">{copy.adminSetupRequiredTitle}</p>
          <p className="text-muted-foreground mt-1">
            {copy.adminSetupRequiredDescription}
          </p>
          <Link
            href="/setup"
            className="text-primary inline-flex min-h-11 items-center font-medium hover:underline pointer-fine:min-h-9"
          >
            {copy.createAdminAccount}
          </Link>
        </div>
      )}
      {currentRefusal && (
        <SignInNotice
          message={copy[currentRefusal]}
          refusal={currentRefusal !== "newLink"}
        />
      )}
      {signOnOnly && !!providers?.length && (
        <p className="text-[15px]">{copy.companyAccount}</p>
      )}
      {signedOut && (
        <p role="status" className="text-muted-foreground text-sm">
          {copy.signedOut}
        </p>
      )}

      {!signOnOnly && (
        <form
          onSubmit={handleSubmit}
          noValidate
          className="space-y-4 sm:space-y-5"
        >
          <div className="space-y-1.5">
            <label htmlFor="email" className="text-[15px] font-semibold">
              {isLogin ? copy.email : copy.signupEmail}
            </label>
            <Input
              ref={emailInput}
              id="email"
              className="min-h-11"
              type="email"
              autoComplete="username"
              placeholder={isLogin ? undefined : copy.signupEmailPlaceholder}
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              aria-invalid={missingEmail || undefined}
              aria-describedby={missingEmail ? "login-email-error" : undefined}
              required
            />
            {missingEmail && (
              <p
                id="login-email-error"
                role="alert"
                className="text-bad text-sm"
              >
                {copy.emailRequired}
              </p>
            )}
          </div>
          <div className="space-y-1.5">
            <label htmlFor="password" className="text-[15px] font-semibold">
              {copy.password}
            </label>
            <div className="flex items-start gap-2">
              <Input
                ref={passwordInput}
                id="password"
                className="min-h-11 min-w-0"
                type={isLogin && showPassword ? "text" : "password"}
                placeholder={
                  isLogin ? undefined : copy.signupPasswordPlaceholder
                }
                autoComplete={isLogin ? "current-password" : "new-password"}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                aria-invalid={
                  missingPassword ||
                  refusal === "invalidCredentials" ||
                  undefined
                }
                aria-describedby={
                  missingPassword ? "login-password-error" : undefined
                }
                required
                minLength={isLogin ? 6 : 8}
              />
              {isLogin && (
                <Button
                  type="button"
                  variant="outline"
                  className="min-h-11 font-semibold"
                  aria-controls="password"
                  onClick={() => setShowPassword(!showPassword)}
                >
                  {showPassword ? copy.hidePassword : copy.showPassword}
                </Button>
              )}
            </div>
            {missingPassword && (
              <p
                id="login-password-error"
                role="alert"
                className="text-bad text-sm"
              >
                {copy.passwordRequired}
              </p>
            )}
          </div>
          <RememberSessionOption
            setup={!isLogin}
            checked={rememberMe}
            onCheckedChange={setRememberMe}
          />
          {registrationError && (
            <p role="alert" className="text-bad text-sm">
              {registrationError}
            </p>
          )}
          <Button
            type="submit"
            className="w-full font-semibold"
            disabled={loading || opening !== null}
          >
            {isLogin
              ? loading
                ? copy.signingIn
                : copy.signIn
              : loading
                ? copy.pleaseWait
                : copy.createAccount}
          </Button>
        </form>
      )}

      {!!providers?.length && (
        <div className="space-y-2">
          {isLogin && !signOnOnly && (
            <div className="text-muted-foreground flex items-center gap-2 text-sm before:flex-1 before:border-t after:flex-1 after:border-t">
              {copy.orContinueWith}
            </div>
          )}
          {providers.map((provider) => (
            <Button
              key={provider.id}
              type="button"
              variant={signOnOnly ? "default" : "outline"}
              className="h-auto w-full break-words whitespace-normal"
              disabled={loading || opening !== null}
              onClick={() => {
                if (submitting.current || openingProvider.current) return;
                openingProvider.current = true;
                flushSync(() => setOpening(provider.id));
                // After a private account was refused, the provider is asked
                // to let the person choose instead of reusing that one. Read
                // from the address: the notice may have changed since.
                const choose =
                  companyRefusal(searchParams.get("error")) === "wrongAccount"
                    ? "&prompt=select_account"
                    : "";
                window.location.href = `/api/v1/auth/oauth/${provider.id}?next=${encodeURIComponent(redirectPath)}&remember_me=${String(rememberMe)}${choose}`;
              }}
            >
              {opening === provider.id
                ? copy.opening(provider.display_name)
                : copy.continueWith(provider.display_name)}
            </Button>
          ))}
        </div>
      )}

      {regularSignupAllowed && (
        <Button
          variant="link"
          type="button"
          className="px-0 text-start whitespace-normal"
          onClick={() => {
            setIsLogin(!isLogin);
            setRefusal(null);
            setRegistrationError("");
            setAttempted(false);
          }}
        >
          {isLogin ? copy.noAccountSignUp : copy.haveAccountSignIn}
        </Button>
      )}

      {!saysWhatToDo(currentRefusal) && (
        <p className="text-muted-foreground mt-7 border-t pt-3 text-[13px] leading-relaxed sm:mt-8 sm:pt-4">
          {linksOffered && isLogin
            ? copy.forgotPassword
            : copy.troubleSigningIn}
        </p>
      )}
    </AuthPage>
  );
}
