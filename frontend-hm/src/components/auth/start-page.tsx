"use client";

import { notFound } from "next/navigation";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type SubmitEvent,
} from "react";

import { AuthPage } from "@/components/auth/auth-page";
import { SignInNotice } from "@/components/auth/sign-in-notice";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  choose,
  currentKey,
  forgetKey,
  look,
  settle,
  signOut,
  whoIsSignedIn,
  type Look,
  type Outcome,
  type Problem,
  type Sent,
} from "@/core/auth/password-link";
import {
  loadRememberLoginPreference,
  saveRememberLoginPreference,
} from "@/core/auth/remember-login";
import { clearChatCodes } from "@/core/channels/code-store";
import { useI18n } from "@/core/i18n/hooks";
import { forgetKeptDrafts } from "@/core/threads/kept-draft";

type Question = (signal: AbortSignal) => Promise<Outcome>;

/** ``signedIn`` is who the server found signed in when it made the page. */
export function StartPage({ signedIn }: { signedIn: string | null }) {
  const { t } = useI18n();
  const copy = t.passwordLink;

  const [now, setNow] = useState<Look | null>(null);
  const [person, setPerson] = useState(signedIn);
  const [password, setPassword] = useState("");
  const [shown, setShown] = useState(false);
  const [problem, setProblem] = useState<Problem | "empty" | null>(null);
  const [busy, setBusy] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  // Only the latest question may go on and change the page.
  const asking = useRef<AbortController>(undefined);
  const told = useRef(false);
  const unsettled = useRef<Sent | null>(null);

  const ask = useCallback(async (question: Question) => {
    asking.current?.abort();
    const { signal } = (asking.current = new AbortController());
    setBusy(true);
    let outcome: Outcome;
    try {
      outcome = await question(signal);
      // Until then it is as the server said when it made the page.
      if (told.current && "look" in outcome && outcome.look?.at === "dead")
        setPerson(await whoIsSignedIn(signal));
    } catch (error) {
      if (signal.aborted) return;
      throw error;
    }
    if (signal.aborted) return;
    told.current = true;
    if ("signedIn" in outcome) {
      const { address } = unsettled.current!;
      const { rememberMe } = loadRememberLoginPreference();
      saveRememberLoginPreference({ email: address, rememberMe });
      forgetKey();
      unsettled.current = null;
      window.location.replace("/workspace/chats/new");
      return;
    }
    setBusy(false);
    if ("problem" in outcome) {
      unsettled.current = null;
      if (outcome.look) setNow(outcome.look);
      setProblem(outcome.problem);
      return;
    }
    unsettled.current = outcome.unsettled ?? null;
    if (!outcome.unsettled && outcome.look.at !== "choose") setPassword("");
    if (outcome.look.at === "somebodyElse") setPerson(outcome.look.signedIn);
    if (outcome.look.at === "choose") setPerson(null);
    setProblem(null);
    setNow(outcome.look);
  }, []);

  const lookAgain = useCallback(
    () =>
      ask(async (signal) => {
        const key = currentKey();
        return key && unsettled.current
          ? settle(
              key,
              unsettled.current,
              loadRememberLoginPreference().rememberMe,
              signal,
            )
          : { look: await look(key, signal) };
      }),
    [ask],
  );

  useEffect(() => {
    const latest = asking;
    const another = () => {
      if (!window.passwordLink?.key) return;
      unsettled.current = null;
      setNow(null);
      setPassword("");
      void lookAgain();
    };
    const restored = (event: PageTransitionEvent) => {
      if (event.persisted) void lookAgain();
    };
    window.addEventListener("hashchange", another);
    window.addEventListener("pageshow", restored);
    void lookAgain();
    return () => {
      latest.current?.abort();
      window.removeEventListener("hashchange", another);
      window.removeEventListener("pageshow", restored);
    };
  }, [lookAgain]);

  // The button that was pressed goes away with its page; its place in the
  // reading order would be lost.
  const at = now?.at;
  const seen = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (seen.current && at && document.activeElement === document.body)
      document.getElementById("auth-content")?.focus();
    seen.current = at;
  }, [at]);
  useEffect(() => {
    if (problem) field.current?.focus();
  }, [problem]);

  if (!now)
    return (
      <AuthPage>
        <p role="status">{t.common.loading}</p>
      </AuthPage>
    );

  const primary = (label: string, onClick: () => void) => (
    <Button
      className="h-auto w-full font-semibold whitespace-normal"
      disabled={busy}
      onClick={onClick}
    >
      {label}
    </Button>
  );
  const leave = (label: string, href: string) => (
    <Button
      asChild
      className="h-auto w-full font-semibold wrap-anywhere whitespace-normal"
    >
      {/* A new document, so that nothing of this one goes along. */}
      <a href={href}>{label}</a>
    </Button>
  );

  switch (now.at) {
    case "missing":
      return notFound();
    case "noKey":
      return <AuthPage title={copy.noKey}>{null}</AuthPage>;
    case "tooMany":
      return (
        <AuthPage>
          <SignInNotice message={t.login.tooManyTries} />
          {primary(t.login.retry, () => void lookAgain())}
        </AuthPage>
      );
    case "unreachable":
      return (
        <AuthPage title={t.workspace.offlineHeading}>
          {primary(t.login.retry, () => void lookAgain())}
        </AuthPage>
      );
    case "dead":
      return (
        <AuthPage title={copy.deadTitle}>
          <p className="wrap-anywhere">
            {person ? copy.signedInAs(person) : copy.deadBody}
          </p>
          {person
            ? leave(copy.open, "/workspace")
            : leave(t.login.signIn, "/login")}
        </AuthPage>
      );
    case "somebodyElse":
      return (
        <AuthPage title={copy.otherTitle}>
          <p className="wrap-anywhere">
            {copy.otherBody(now.address, now.signedIn)}
          </p>
          <p>{copy.otherHint}</p>
          {primary(t.workspace.logout, () => {
            clearChatCodes();
            void forgetKeptDrafts();
            void ask(async (signal) => ({
              look: (await signOut(signal))
                ? await look(currentKey(), signal)
                : { at: "unreachable" },
            }));
          })}
        </AuthPage>
      );
  }

  const { address } = now;
  const save = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    const key = currentKey();
    if (busy || !key) return;
    // Counted as the server does, which takes such a picture as one letter.
    const letters = Array.from(password).length;
    setProblem(null);
    if (letters < 8) {
      setProblem(letters ? "tooShort" : "empty");
      field.current?.focus();
      return;
    }
    const sent = { address, password };
    unsettled.current = sent;
    void ask((signal) =>
      choose(key, sent, loadRememberLoginPreference().rememberMe, signal),
    );
  };
  const problems = {
    empty: t.login.passwordRequired,
    tooShort: t.settings.account.passwordTooShort,
    tooCommon: t.settings.account.passwordTooCommon,
    tooMany: t.login.tooManyTries.join(" "),
    notSaved: copy.notSaved,
  };
  const [before, after] = copy.signInAs;

  return (
    <AuthPage
      title={now.kind === "first" ? copy.setUpTitle : copy.newPasswordTitle}
    >
      {/* Anybody can send the link of an account of their own: whoever chooses
          a password must see and hear whose account it is. */}
      <p id="whose-account">
        {before}
        <strong className="wrap-anywhere">{address}</strong>
        {after}
      </p>
      <form onSubmit={save} noValidate className="space-y-4">
        {/* For password managers, which else ask for the address or guess it. */}
        <input
          className="sr-only"
          type="text"
          name="username"
          autoComplete="username"
          value={address}
          readOnly
          tabIndex={-1}
          aria-hidden="true"
        />
        <div className="space-y-1.5">
          <label
            htmlFor="new-password"
            className="block text-[0.9375rem] font-semibold"
          >
            {copy.choose}
          </label>
          <div className="flex flex-wrap items-start gap-2">
            <Input
              ref={field}
              id="new-password"
              name="new-password"
              className="min-h-11 min-w-0 flex-1 basis-40"
              type={shown ? "text" : "password"}
              autoComplete="new-password"
              autoCapitalize="none"
              spellCheck={false}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              aria-invalid={problem !== null || undefined}
              aria-describedby={
                problem
                  ? "whose-account password-problem password-rule"
                  : "whose-account password-rule"
              }
            />
            <Button
              type="button"
              variant="outline"
              className="min-h-11 font-semibold"
              aria-controls="new-password"
              onClick={() => setShown(!shown)}
            >
              {shown ? t.login.hidePassword : t.login.showPassword}
            </Button>
          </div>
          <p
            id="password-rule"
            className="text-muted-foreground text-[0.8125rem]"
          >
            {t.settings.account.passwordHint}
          </p>
        </div>
        {problem && (
          <p id="password-problem" role="alert" className="text-bad text-sm">
            {problems[problem]}
          </p>
        )}
        <Button
          type="submit"
          aria-describedby="whose-account"
          className="h-auto w-full font-semibold whitespace-normal"
          disabled={busy}
        >
          {busy ? t.login.signingIn : copy.save}
        </Button>
      </form>
    </AuthPage>
  );
}
