"use client";

import {
  CheckCircle2Icon,
  CheckIcon,
  Loader2Icon,
  MessageCircleQuestionMarkIcon,
} from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { useConversationFiles } from "@/components/workspace/chats/conversation-files";
import { useI18n } from "@/core/i18n/hooks";
import {
  buildHumanInputFormSubmissionValue,
  buildHumanInputFormSummary,
  buildInitialHumanInputFormValues,
  createHumanInputOptionResponse,
  createHumanInputTextResponse,
  readHumanInputFormValue,
  type HumanInputField,
  type HumanInputFormValue,
  type HumanInputOption,
  type HumanInputRequest,
  type HumanInputResponse,
} from "@/core/messages/human-input";
import { isIMEComposing } from "@/lib/ime";
import { cn } from "@/lib/utils";

import { MarkdownContent } from "./markdown-content";

export type HumanInputSubmitResult = boolean | void;

export function shouldSubmitHumanInputTextOnKeyDown(
  event: KeyboardEvent<HTMLTextAreaElement>,
  isComposing = false,
) {
  return (
    event.key === "Enter" &&
    !event.shiftKey &&
    !isIMEComposing(event, isComposing)
  );
}

function isEmptyFieldValue(value: HumanInputFormValue | undefined) {
  if (value === undefined) {
    return true;
  }
  if (typeof value === "string") {
    return value.trim().length === 0;
  }
  if (Array.isArray(value)) {
    return value.length === 0;
  }
  return value === false;
}

export function findMissingRequiredFields(
  fields: HumanInputField[],
  values: Record<string, HumanInputFormValue>,
) {
  // Own-property reads only: field names like "toString" must never resolve
  // to inherited Object.prototype members and satisfy required validation.
  return fields.filter(
    (field) =>
      field.required &&
      isEmptyFieldValue(readHumanInputFormValue(values, field.name)),
  );
}

function FormFieldInput({
  field,
  value,
  disabled,
  selectPlaceholder,
  controlId,
  labelId,
  invalid,
  errorId,
  onChange,
}: {
  field: HumanInputField;
  value: HumanInputFormValue | undefined;
  disabled: boolean;
  selectPlaceholder: string;
  controlId: string;
  labelId: string;
  invalid: boolean;
  errorId?: string;
  onChange: (value: HumanInputFormValue) => void;
}) {
  const stringValue = typeof value === "string" ? value : "";
  const ariaProps = {
    "aria-required": field.required || undefined,
    "aria-invalid": invalid || undefined,
    "aria-describedby": invalid ? errorId : undefined,
  };

  if (field.type === "textarea") {
    return (
      <Textarea
        id={controlId}
        className="min-h-20 resize-y text-sm"
        disabled={disabled}
        placeholder={field.placeholder}
        value={stringValue}
        onChange={(event) => onChange(event.target.value)}
        {...ariaProps}
      />
    );
  }

  if (field.type === "select") {
    return (
      <Select
        disabled={disabled}
        value={stringValue}
        onValueChange={(next) => onChange(next)}
      >
        <SelectTrigger
          id={controlId}
          className="w-full"
          aria-labelledby={labelId}
          {...ariaProps}
        >
          <SelectValue placeholder={field.placeholder ?? selectPlaceholder} />
        </SelectTrigger>
        <SelectContent>
          {(field.options ?? []).map((option) => (
            <SelectItem key={option.id} value={option.value}>
              {option.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    );
  }

  if (field.type === "multi_select") {
    const selectedValues = Array.isArray(value) ? value : [];
    return (
      <div
        id={controlId}
        className="flex flex-wrap gap-2"
        role="group"
        aria-labelledby={labelId}
        aria-describedby={invalid ? errorId : undefined}
      >
        {(field.options ?? []).map((option) => {
          const selected = selectedValues.includes(option.value);
          return (
            <Button
              key={option.id}
              className={cn(
                "h-8 w-fit rounded-md px-2.5 text-left leading-5 whitespace-normal",
                selected && "border-primary/40 bg-primary/10",
              )}
              aria-pressed={selected}
              disabled={disabled}
              type="button"
              variant="outline"
              onClick={() => {
                onChange(
                  selected
                    ? selectedValues.filter((entry) => entry !== option.value)
                    : [...selectedValues, option.value],
                );
              }}
            >
              <span
                className={cn(
                  "border-border flex size-3.5 shrink-0 items-center justify-center rounded-sm border",
                  selected &&
                    "border-primary bg-primary text-primary-foreground",
                )}
                aria-hidden
              >
                {selected ? <CheckIcon className="size-2.5" /> : null}
              </span>
              {option.label}
            </Button>
          );
        })}
      </div>
    );
  }

  return (
    <Input
      id={controlId}
      className="text-sm"
      disabled={disabled}
      placeholder={field.placeholder}
      type={
        field.type === "number"
          ? "number"
          : field.type === "date"
            ? "date"
            : "text"
      }
      value={stringValue}
      onChange={(event) => onChange(event.target.value)}
      {...ariaProps}
    />
  );
}

export function HumanInputCard({
  request,
  disabled = false,
  pending = false,
  showSubmitFailure = false,
  answeredResponse = null,
  onSubmit,
}: {
  request: HumanInputRequest;
  disabled?: boolean;
  pending?: boolean;
  showSubmitFailure?: boolean;
  answeredResponse?: HumanInputResponse | null;
  onSubmit?: (
    response: HumanInputResponse,
  ) => HumanInputSubmitResult | Promise<HumanInputSubmitResult>;
}) {
  const { t } = useI18n();
  const conversation = useConversationFiles();
  const website =
    request.source === "sandbox_network" &&
    request.input_mode === "single_choice";
  const synth = website ? conversation.agent : null;
  const options = (request.options ?? []).filter(
    (option) => !synth || option.id !== "allow_sandbox",
  );
  const lifetime =
    website &&
    !synth &&
    options.length === 3 &&
    ["deny", "allow_temporary", "allow_sandbox"].every((id) =>
      options.some((option) => option.id === id),
    );
  const network =
    request.details && (synth || lifetime)
      ? {
          host: `${request.details.host}:${request.details.port}`,
          duration: t.sandboxNetwork.duration(request.details.ttl_seconds),
        }
      : null;
  const outcome =
    synth && conversation.networkOutcomes?.get(request.request_id);
  const networkRefused =
    !!synth &&
    conversation.refusedNetworkRequests?.has(request.request_id) === true;
  const networkChoice =
    (synth || network) && answeredResponse?.response_kind === "option"
      ? answeredResponse.option_id
      : null;
  const networkAnswer =
    networkChoice === "allow_temporary"
      ? network
        ? t.sandboxNetwork.choseAllow(network.host, network.duration)
        : t.sandboxNetwork.selectedAllow
      : networkChoice === "deny"
        ? network
          ? t.sandboxNetwork.choseDeny(network.host)
          : t.sandboxNetwork.selectedDeny
        : networkChoice === "allow_sandbox" && lifetime && network
          ? t.sandboxNetwork.choseLifetime(network.host)
          : null;
  const answerText = networkRefused
    ? null
    : (networkAnswer ??
      (answeredResponse
        ? t.humanInput.answeredValue(answeredResponse.value)
        : null));
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [submitFailed, setSubmitFailed] = useState(false);
  const [unsentOption, setUnsentOption] = useState<string | null>(null);
  const [isComposing, setIsComposing] = useState(false);
  const [formValues, setFormValues] = useState<
    Record<string, HumanInputFormValue>
  >(() => buildInitialHumanInputFormValues(request.fields ?? []));
  const [invalidFieldNames, setInvalidFieldNames] = useState<Set<string>>(
    () => new Set(),
  );
  const titleId = useId();
  const textInputId = useId();
  const formFieldIdBase = useId();
  const formErrorId = `${formFieldIdBase}-error`;
  const isForm = request.input_mode === "form";
  const allowText =
    request.input_mode === "free_text" ||
    request.input_mode === "choice_with_other";
  const fields = request.fields ?? [];
  const readOnly = !onSubmit;
  const isDisabled =
    disabled || pending || Boolean(answeredResponse) || readOnly;
  const statusLabel = outcome
    ? null
    : answeredResponse
      ? t.humanInput.answered
      : pending
        ? t.humanInput.pending
        : readOnly
          ? t.humanInput.readOnly
          : null;

  const submitResponse = async (response: HumanInputResponse) => {
    if (isDisabled || !onSubmit) {
      return;
    }
    setError("");
    const result = await onSubmit(response);
    if (showSubmitFailure) {
      setSubmitFailed(result === false);
      setUnsentOption(
        result === false && response.response_kind === "option"
          ? response.value
          : null,
      );
    }
    if (result !== false && response.response_kind === "text") {
      setText("");
    }
  };

  // Disabling a focused button sends focus to the document. Keep it on
  // the request while waiting and return it only if the choice is still open.
  const card = useRef<HTMLElement>(null);
  const chosen = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (!chosen.current || pending) return;
    if (!isDisabled && !outcome && document.activeElement === card.current)
      chosen.current.focus({ preventScroll: true });
    chosen.current = null;
  }, [isDisabled, outcome, pending, submitFailed, unsentOption]);
  const handleOptionClick = (
    option: HumanInputOption,
    trigger: HTMLButtonElement,
  ) => {
    if (synth) {
      chosen.current = trigger;
      card.current?.focus({ preventScroll: true });
    }
    void submitResponse(createHumanInputOptionResponse(request, option));
  };

  const handleFormValueChange = (name: string, value: HumanInputFormValue) => {
    const remaining = new Set(invalidFieldNames);
    remaining.delete(name);
    setInvalidFieldNames(remaining);
    // Keep the error node mounted while other fields are still invalid —
    // their aria-describedby must keep pointing at an existing element.
    if (remaining.size === 0) {
      setError("");
    }
    setFormValues((previous) => ({ ...previous, [name]: value }));
  };

  const handleFormSubmit = (event: { preventDefault(): void }) => {
    event.preventDefault();
    const missing = findMissingRequiredFields(fields, formValues);
    if (missing.length > 0) {
      setInvalidFieldNames(new Set(missing.map((field) => field.name)));
      setError(t.humanInput.requiredError);
      return;
    }
    // Per the request-side-only protocol scope, form answers are submitted as
    // a readable v1 text response — no structured response kind is introduced.
    // The submitted value carries a JSON block keyed by stable field names so
    // the model can reconstruct the mapping unambiguously.
    if (!buildHumanInputFormSummary(request, formValues).trim()) {
      setError(t.humanInput.emptyError);
      return;
    }
    void submitResponse(
      createHumanInputTextResponse(
        request,
        buildHumanInputFormSubmissionValue(request, formValues),
      ),
    );
  };

  const handleTextSubmit = (event: { preventDefault(): void }) => {
    event.preventDefault();
    const value = text.trim();
    if (!value) {
      setError(t.humanInput.emptyError);
      return;
    }
    void submitResponse(createHumanInputTextResponse(request, value));
  };

  const handleTextKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (shouldSubmitHumanInputTextOnKeyDown(event, isComposing)) {
      event.preventDefault();
      const value = text.trim();
      if (!value) {
        setError(t.humanInput.emptyError);
        return;
      }
      void submitResponse(createHumanInputTextResponse(request, value));
    }
  };

  const submissionFailure =
    showSubmitFailure && submitFailed && !answeredResponse && !outcome ? (
      <p className="text-destructive text-sm" role="alert">
        {t.humanInput.submitFailed}
      </p>
    ) : null;
  const footerFailure =
    isForm || (allowText && unsentOption === null) ? submissionFailure : null;
  const footerClasses = cn(
    "flex min-h-9 justify-between gap-2",
    footerFailure ? "items-end" : "flex-wrap items-center",
  );

  const submitStatus = (errorId: string, announceError = false) => (
    <div className={cn(footerFailure && "min-w-0 flex-1 space-y-1")}>
      {error ? (
        <p
          className="text-destructive text-sm"
          id={errorId}
          role={announceError ? "alert" : undefined}
        >
          {error}
        </p>
      ) : answeredResponse ? (
        <p className="text-muted-foreground text-sm" aria-live="polite">
          {answerText}
        </p>
      ) : null}
      {footerFailure}
    </div>
  );

  const submitFooter = (
    <div className={footerClasses}>
      {submitStatus(formErrorId, true)}
      <Button
        className={cn("min-w-24", footerFailure && "shrink-0")}
        disabled={isDisabled}
        type="submit"
        variant="secondary"
      >
        {pending ? <Loader2Icon className="size-4 animate-spin" /> : null}
        {t.humanInput.submit}
      </Button>
    </div>
  );

  return (
    <section
      ref={card}
      tabIndex={synth ? -1 : undefined}
      data-theme-part="card"
      aria-labelledby={titleId}
      className="border-border bg-card/70 text-card-foreground rounded-lg border p-4 shadow-xs"
      data-testid="human-input-card"
    >
      <div className="flex items-start gap-3">
        <div
          data-theme-part="tile"
          className="bg-primary/10 text-primary mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md"
        >
          <MessageCircleQuestionMarkIcon className="size-4" />
        </div>
        <div className="min-w-0 flex-1 space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0 space-y-1">
              <h2 id={titleId} className="text-sm leading-5 font-medium">
                {network || outcome
                  ? t.sandboxNetwork.title
                  : (request.title ?? t.toolCalls.needYourHelp)}
              </h2>
              {!outcome && !networkAnswer && (network || request.context) ? (
                <div className="text-muted-foreground text-sm leading-6">
                  <MarkdownContent
                    content={
                      network ? t.sandboxNetwork.neverAllowed : request.context!
                    }
                    isLoading={false}
                  />
                </div>
              ) : null}
            </div>
            {statusLabel ? (
              <Badge
                className={cn(
                  "h-6 rounded-md px-2",
                  pending && "gap-1.5",
                  answeredResponse &&
                    "border-primary/20 bg-primary/10 text-primary",
                )}
                variant={answeredResponse ? "outline" : "secondary"}
              >
                {pending ? (
                  <Loader2Icon className="size-3 animate-spin" />
                ) : null}
                {answeredResponse ? (
                  <CheckCircle2Icon className="size-3" />
                ) : null}
                {statusLabel}
              </Badge>
            ) : null}
          </div>

          {(!network || !networkAnswer || networkRefused || outcome) &&
            (!outcome || network) && (
              <div className="text-foreground text-sm leading-6">
                {network ? (
                  <p className="wrap-anywhere">
                    {outcome || networkAnswer
                      ? network.host
                      : synth
                        ? t.sandboxNetwork.blocked(
                            synth.name,
                            network.host,
                            network.duration,
                            conversation.providerLabel ?? null,
                          )
                        : t.sandboxNetwork.chat(network.host, network.duration)}
                  </p>
                ) : (
                  <MarkdownContent
                    content={request.question}
                    isLoading={false}
                  />
                )}
              </div>
            )}

          {outcome && synth && (
            <p role="alert" className="text-sm leading-6 wrap-anywhere">
              {outcome === "expired"
                ? answeredResponse
                  ? t.sandboxNetwork.expiredBeforeDecision
                  : t.sandboxNetwork.expired
                : t.sandboxNetwork.unapplied(synth.name)}
            </p>
          )}
          {synth &&
            !network &&
            !outcome &&
            !answeredResponse &&
            options.some((option) => option.id === "deny") && (
              <p className="text-sm leading-6">{t.sandboxNetwork.denyEffect}</p>
            )}
          {!outcome && networkRefused && synth && (
            <p role="alert">{t.sandboxNetwork.managersOnly(synth.name)}</p>
          )}
          {isForm ? (
            <form className="space-y-4" onSubmit={handleFormSubmit}>
              {fields.map((field, index) => {
                const controlId = `${formFieldIdBase}-${index}`;
                const labelId = `${controlId}-label`;
                const fieldValue = readHumanInputFormValue(
                  formValues,
                  field.name,
                );
                const invalid = invalidFieldNames.has(field.name);

                if (field.type === "checkbox") {
                  const checked = fieldValue === true;
                  // Native checkbox: real role/checked semantics for assistive
                  // technology instead of an aria-pressed button. No HTML
                  // `required` attribute — native constraint validation would
                  // intercept the form's custom submit handling.
                  return (
                    <label
                      key={field.name}
                      className="flex cursor-pointer items-center gap-2 text-sm leading-5"
                      htmlFor={controlId}
                    >
                      <input
                        id={controlId}
                        checked={checked}
                        disabled={isDisabled}
                        type="checkbox"
                        aria-required={field.required || undefined}
                        aria-invalid={invalid || undefined}
                        aria-describedby={invalid ? formErrorId : undefined}
                        onChange={(event) =>
                          handleFormValueChange(
                            field.name,
                            event.target.checked,
                          )
                        }
                      />
                      {field.label}
                      {field.required ? (
                        <>
                          <span className="text-destructive" aria-hidden>
                            *
                          </span>
                          <span className="sr-only">
                            {t.humanInput.requiredA11yLabel}
                          </span>
                        </>
                      ) : null}
                    </label>
                  );
                }

                return (
                  <div key={field.name} className="space-y-1.5">
                    <label
                      className="text-sm leading-5 font-medium"
                      htmlFor={controlId}
                      id={labelId}
                    >
                      {field.label}
                      {field.required ? (
                        <>
                          <span className="text-destructive ml-0.5" aria-hidden>
                            *
                          </span>
                          <span className="sr-only">
                            {t.humanInput.requiredA11yLabel}
                          </span>
                        </>
                      ) : null}
                    </label>
                    <FormFieldInput
                      controlId={controlId}
                      disabled={isDisabled}
                      errorId={formErrorId}
                      field={field}
                      invalid={invalid}
                      labelId={labelId}
                      selectPlaceholder={t.humanInput.selectPlaceholder}
                      value={fieldValue}
                      onChange={(value) =>
                        handleFormValueChange(field.name, value)
                      }
                    />
                  </div>
                );
              })}
              {submitFooter}
            </form>
          ) : null}

          {!isForm && !outcome && !networkAnswer && options.length > 0 ? (
            <div className="grid gap-2">
              {options.map((option) => (
                <Button
                  key={option.id}
                  className={cn(
                    "min-h-11 w-full justify-start rounded-md px-3 py-2 text-left leading-5 whitespace-normal",
                    lifetime && "h-auto",
                    unsentOption === option.value && "border-primary bg-accent",
                  )}
                  aria-pressed={
                    unsentOption === null
                      ? undefined
                      : unsentOption === option.value
                  }
                  disabled={isDisabled}
                  type="button"
                  variant="outline"
                  onClick={(event) =>
                    handleOptionClick(option, event.currentTarget)
                  }
                >
                  <span className="min-w-0 wrap-break-word whitespace-pre-wrap">
                    {(network || synth) && option.id === "deny"
                      ? t.sandboxNetwork.denyRequest
                      : network && option.id === "allow_temporary"
                        ? t.sandboxNetwork.allow(network.duration)
                        : network && lifetime && option.id === "allow_sandbox"
                          ? t.sandboxNetwork.untilClosed
                          : option.label}
                  </span>
                </Button>
              ))}
            </div>
          ) : null}

          {allowText ? (
            <form className="space-y-2" onSubmit={handleTextSubmit}>
              <label className="sr-only" htmlFor={textInputId}>
                {t.humanInput.otherLabel}
              </label>
              <Textarea
                id={textInputId}
                aria-invalid={Boolean(error)}
                aria-describedby={error ? `${textInputId}-error` : undefined}
                className="min-h-20 resize-y text-sm"
                disabled={isDisabled}
                placeholder={t.humanInput.otherPlaceholder}
                value={text}
                onChange={(event) => {
                  setText(event.target.value);
                  if (error) {
                    setError("");
                  }
                }}
                onCompositionEnd={() => setIsComposing(false)}
                onCompositionStart={() => setIsComposing(true)}
                onKeyDown={handleTextKeyDown}
              />
              <div className={footerClasses}>
                {submitStatus(`${textInputId}-error`)}
                <Button
                  className={cn("min-w-24", footerFailure && "shrink-0")}
                  disabled={isDisabled}
                  type="submit"
                  variant="secondary"
                >
                  {pending ? (
                    <Loader2Icon className="size-4 animate-spin" />
                  ) : null}
                  {t.humanInput.submit}
                </Button>
              </div>
            </form>
          ) : null}

          {!allowText && !isForm && !outcome && answeredResponse ? (
            <p
              className="text-muted-foreground text-sm wrap-anywhere"
              aria-live="polite"
            >
              {answerText}
            </p>
          ) : null}
          {!footerFailure && submissionFailure}
        </div>
      </div>
    </section>
  );
}
