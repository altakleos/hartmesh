import { DEFAULT_PRODUCT_NAME } from "@/core/product";

import { connectionsEn } from "./connections-en";
import type { Translations } from "./types";

export const scheduledTaskOverviewEnglish = {
  active: "Active",
  paused: "Paused",
  finished: "Finished",
  newTask: "New task",
  count: (count: number, limit: number) => `${count} of ${limit}`,
  next: (when: string) => `Next: ${when}`,
  repeatFailure: "Did not finish last time",
  running: "Running now",
  waiting: "Waiting to start",
  stoppedItself: "Stopped itself",
  autoPaused: (product: string) => `Paused by ${product}`,
  doneDay: (day: string) => `Done ${day}`,
  finishedDay: (day: string) => `Finished ${day}`,
  failedDay: (day: string) => `Did not finish ${day}`,
  didNotRunDay: (day: string) => `Did not run ${day}`,
  notRunning: "Not running now",
  showMore: (count: number) => `Show ${count} more`,
  choose:
    "Choose a task to see what it does, when it runs and what it has done.",
  loading: "Loading your scheduled tasks",
  loadFailed:
    "Your scheduled tasks could not be loaded. They are still saved, and they still run. Check your connection and try again.",
  retry: "Try again",
  emptyTitle: "No scheduled tasks yet",
  empty: (product: string) =>
    `A scheduled task is something ${product} does at a time you set, with nobody watching: every Monday morning, or once next Friday. Each time, it answers in a conversation you can read later.`,
  filtered: (title: string) =>
    `Showing the tasks made in “${title}” or answering in it.`,
  showAll: "Show all tasks",
  emptyFilteredTitle: "No scheduled task belongs to this conversation",
  emptyFiltered:
    "A scheduled task can add its answer to this conversation each time it runs, and read what it answered before.",
  yesterday: "yesterday",
  today: "today",
  tomorrow: "tomorrow",
  dayAndTime: (day: string, clock: string) => `${day} at ${clock}`,
  zone: (name: string) => `${name} time`,
  besideZone: (when: string, place: string) => `${when}, ${place}`,
  inZone: (place: string) => `Times are in ${place}.`,
  schedule: {
    once: "Once",
    daily: (time: string) => `Every day at ${time}`,
    weekdays: (time: string) => `Every weekday at ${time}`,
    weekly: (days: string, time: string) => `Every ${days} at ${time}`,
    monthly: (day: number, time: string) =>
      `Every month on the ${day}${[11, 12, 13].includes(day) ? "th" : (({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[day % 10] ?? "th")} at ${time}`,
    hourly: "Every hour, on the hour",
    hourlyPast: (minute: number) => `Every hour at ${minute} minutes past`,
    custom: (expression: string) => `A custom schedule (${expression})`,
    interval: (duration: string) => `Every ${duration}`,
  },
  what: "What it does",
  showAllPrompt: "Show all of it",
  when: "When",
  where: "Where it answers",
  history: "History",
  runsNext: (when: string) => `Runs next ${when}.`,
  runsOnce: (when: string) => `Runs ${when}.`,
  lastDone: (when: string) => `Last time: ${when}, done.`,
  lastFailed: (when: string) => `Last time: ${when}, it did not finish.`,
  hasNotRun: "It has not run yet.",
  dueNow: "Due now. It starts within a minute.",
  failedAt: (when: string) => `It did not finish ${when}.`,
  againAt: (when: string) => `It will try again ${when}.`,
  manualDone: (when: string) => `You ran it yourself ${when}, and it finished.`,
  waitingFull:
    "Waiting to start. Other work is ahead of it. It starts by itself when its turn comes.",
  waitingPause: "To take it out of the line, choose Pause under More.",
  runningAt: (time: string) => `It started at ${time}.`,
  manualStart: (time: string) => `You started it at ${time}.`,
  pausedFull: "Paused. It will not run until you resume it.",
  pausedDetail: "It will not run until you resume it.",
  selfAt: (when: string) => `It stopped itself ${when}.`,
  selfCondition: (condition: string) =>
    `What you told it to wait for had happened: “${condition}”`,
  goalPause: (product: string, day: string) =>
    `${product} paused this task ${day}. Three times in a row it finished without reaching its goal, so it stopped trying. Look at what it answered, then change what it does or resume it.`,
  badSchedule: (product: string) =>
    `${product} paused this task: it can no longer work out when to run it. Edit the task and set when it runs.`,
  doneAt: (when: string) => `Done. It ran ${when}.`,
  finishedRuns: (count: number) =>
    `Finished. It has run the ${count} times it was given.`,
  finishedEnd: "Finished. It reached the last day it was given.",
  didNotRun: "It did not run.",
  onceOnly: "It was set to run once, so it will not try again by itself.",
  taskGone: "This task no longer exists",
  goneDetail:
    "It may have been deleted. The conversations it made are still in Chats.",
  scheduled: (when: string) =>
    `Scheduled. It runs first ${when}. To see what it does before then, run it once now.`,
  saved: "Saved.",
  shortestMonth: (day: number) =>
    `In a month with fewer than ${day} days it does not run.`,
  stopsAfter: (max: number, used: number) =>
    `It stops after ${max} times. It has run ${used}.`,
  allRunsUsed: (max: number) =>
    `It was given ${max} times, and has run them all.`,
  stopsOn: (day: string) => `It stops on ${day}.`,
  stopsWhen: (condition: string) =>
    `It also stops itself when this has happened: “${condition}”`,
  goal: (goal: string) =>
    `Each time, it checks itself against this goal: “${goal}”`,
  conversationBounds: (product: string) =>
    `${product} set this task up in a conversation, at your request. What it stops at was set there and cannot be changed on this page.`,
  agent: (name: string) => `Your agent “${name}” does it.`,
  fresh: "In a new conversation each time. Each one is a row under History.",
  reuseBefore: "In the conversation ",
  reuseAfter: ", every time. It can read what it answered before.",
  reuseGone:
    "The conversation it answered in is gone. Edit the task and choose where it answers.",
  openConversation: "Open the conversation",
  ended: {
    success: "Done",
    unmet: "Finished, goal not reached",
    failed: "Did not finish",
    interrupted: "Stopped",
    skipped: "Skipped",
    queued: "Waiting to start",
    launching: "Running now",
    running: "Running now",
  },
  manual: "· started by you",
  openHistory: (when: string, result: string) =>
    `${when}: ${result}. Open the conversation`,
  showOlder: "Show older",
  more: "More",
  runNow: "Run now",
  runNowHint: "Once, now. Its times stay as they are.",
  makeCopy: "Make a copy",
  copyHint: "A new task that starts with the same words.",
  copyFinishedHint: "A new task with the same words, for you to schedule.",
  copyTitle: (name: string) => `${name} (copy)`,
  deleteAction: "Delete…",
  afterFinish: "When it has finished",
  deleteTitle: "Delete this task?",
  deleteHint:
    "It will not run again. The conversations it made stay in Chats. A deleted task cannot be brought back.",
  deleteWaiting: "It is waiting to start, and it will not start.",
  deleted: (name: string) => `Deleted “${name}”.`,
  scheduleAgain: "Schedule it again",
  newLimit: (limit: number) =>
    `You have ${limit} active scheduled tasks, the most each person can have here. To add one, pause or delete a task, or wait for one to finish.`,
  resumeLimit: (count: number, limit: number) =>
    `You have ${count} active scheduled tasks, and the most each person can have here is ${limit}. Pause or delete one first.`,
  resumeMoreLimit: (count: number) =>
    `You have ${count} active tasks, the most each person can have here. Pause or delete one first.`,
  overLimit: (count: number, limit: number) =>
    `You have ${count} active scheduled tasks and the most each person can have here is ${limit}. They keep running. To add or resume one, pause or delete tasks until fewer than ${limit} are active.`,
  why: {
    time_limit: (duration: string) =>
      `It was still working after ${duration}, the longest a task may work here.`,
    restart: (product: string) => `${product} restarted while it was working.`,
    queue_timeout: "It waited too long behind other tasks and was given up.",
    paused_while_queued: "It was waiting to start when the task was paused.",
    interrupted: "It was stopped before it finished.",
    sandbox_capacity_exceeded: (product: string) =>
      `${product} was busy with other work, so the task's tools could not run.`,
    loop_capped: "It kept repeating the same step, so it was stopped.",
    token_capped:
      "It had more to read and write than one task may, so it stopped.",
    safety_capped: (product: string) =>
      `${product} would not go on with what it was asked, so it stopped.`,
    model_length_capped: "Its answer was too long and was cut off.",
    subagent_limit_capped:
      "It tried to split the work into more parts than a task may, so some of it was not done.",
    conversation_gone: "The conversation it answers in is gone.",
    unknown: "Something went wrong while it was working.",
  },
  advice: {
    less: "Give it less to do, or split it into two tasks.",
    runNow: "Press Run now to try again.",
    precise: "Say more exactly what it should do, then run it again.",
    check: "Check what the task asks for.",
    shorter: "Ask for a shorter answer.",
    editPlace: "Edit the task and choose where it answers.",
    unknown: (who: string) =>
      `Press Run now to try again. If it happens again, tell ${who}.`,
    admin: "an administrator",
  },
  pageRefusal: {
    task_running: "This task is running now. Try again when it has finished.",
    run_queued:
      "This task is waiting to start. Try again when it has finished, or choose Pause under More to take it out of the line.",
    task_changed:
      "This task was changed somewhere else in the meantime. Here it is as it is now. Make your change again.",
    task_finished:
      "This task has finished. Use Schedule it again to give it a new time.",
    scheduler_unavailable:
      "Scheduled tasks are not available right now. Try again in a few minutes.",
    trigger_failed:
      "The task could not be started. Nothing has changed. Try again.",
    endTime:
      "This task's last day has passed, and this page cannot change it. Use Make a copy to start a new one.",
    times: (maximum: number) =>
      `This task has run all ${maximum} of its times, and this page cannot raise that number. Use Make a copy to start a new one.`,
    quota: (limit: number) =>
      `It was not resumed. You have ${limit} active scheduled tasks, the most each person can have here. Pause or delete a task first.`,
    unavailable: (who: string) =>
      `A task cannot be added now. Scheduled tasks are not running here, so it would never run. ${who}`,
    other: (product: string, who: string) =>
      `${product} did not accept this. Try again. If it happens again, tell ${who}.`,
  },
  schedulerCopy: {
    not_running:
      "Scheduled tasks are not running here right now. Your tasks are saved, and their times will not arrive until this is fixed. You can still start one yourself with Run now, and you cannot add a task.",
    disabled_by_configuration:
      "Scheduled tasks are switched off here. Your tasks are saved, and their times will not arrive. You can still start one yourself with Run now, and you cannot add a task.",
    unavailable:
      "Scheduled tasks cannot run here. Your tasks are saved, and nothing can run them.",
    taskNotRunning:
      "Scheduled tasks are not running here right now. This task is saved, and its time will not arrive until this is fixed. You can still start it yourself.",
    taskDisabled:
      "Scheduled tasks are switched off here. This task is saved, and its time will not arrive. You can still start it yourself.",
    taskUnavailable:
      "Scheduled tasks cannot run here. This task is saved, and nothing can run it.",
    askStart: (provider: string) => `Ask ${provider} to start them again.`,
    askSwitchOn: (provider: string) => `Ask ${provider} to switch them on.`,
    askAdd: (provider: string) => `Ask ${provider} to add them.`,
  },
  askAdmin: "Ask an administrator.",
  showDetails: "Details",
  detail: (message: string) => `Detail: ${message}`,
};

export function createEnUS(product: string): Translations {
  const storageWait = (provider: string | null) =>
    provider
      ? `Chats work without files until ${provider} has fixed this.`
      : "Chats work without files until this is fixed.";
  return {
    connections: connectionsEn,
    people: {
      you: "You",
      youInline: "you",
      formerNamed: (person) => `${person} (no longer active)`,
      former: "a former colleague",
      unknown: "a colleague",
    },
    attention: {
      navCount: (pending) => `${pending} waiting for your reply`,
      waitingOwner: (name) =>
        `${name} has no owner. Its questions wait for the next owner.`,
      title: "Attention",
      pending: "Needs your input",
      answered: "Awaiting check",
      all: "Shared requests",
      empty: "No requests in this view.",
      unavailable:
        "Attention is unavailable with the current deployment or permissions.",
      notice: (name) =>
        `A reply is saved and starts nothing. To let ${name ?? "the synth"} continue, open the assignment and press Resume.`,
      question: "Question",
      reason: "Why it is needed",
      expected: "Expected response",
      information: "Information",
      decision: "Decision",
      review: "Outcome review",
      create: "Request human input",
      purpose: "Purpose",
      choices: "Choices (one per line, optional)",
      shared: (name) =>
        `Everyone ${name} is shared with can read questions and replies.`,
      send: "Supply response",
      supplied: "Information supplied",
      cannot_provide: "Cannot provide",
      text: "Response",
      choice: "Choice",
      disposition: "Response type",
      read: "Mark read",
      readNotice: "Reading does not resolve this request.",
      history: "Request history",
      responses: "Human responses",
      withdraw: "Withdraw request",
      note: "Decision or withdrawal reason",
      decide: "Record binding decision",
      accept: "Accept outcome statement",
      ack: "I reviewed this exact outcome statement and responses. Current source contents are unchecked.",
      refresh: "Refresh",
      reset: "Discard stale form and reload",
      stale:
        "The request changed. Review its current question before replying.",
      retry: "Retry exact submission",
      unconfirmed:
        "It is not confirmed that this was saved. Retry the exact submission; nothing is saved twice.",
      saved: "Saved",
      closed: "Closed",
      back: "Previous",
      next: "Next",
      openWork: "Open the assignment",
      file: "Existing file reference",
      space: "Space",
      path: "Relative file path",
      fileNotice: (name) =>
        `A reference points to a file that ${name} already has; it does not give the file to ${name}. Give ${name} the file first, on ${name}'s Files tab or by attaching it in a conversation with ${name}, then reference it here.`,
      requestLink: "View requests in Attention",
      unchecked: "Current file contents are unchecked.",
      noAssessment: (name) =>
        `The reply is saved. To let ${name} use it, open the assignment and press Resume.`,
      outcome: "Reported outcome statement",
      state: "Request state",
      activity: "Last activity",
      sources: "Source references",
      noPermission: "You do not have permission to see requests.",
      unavailableStill: (name) =>
        `You can still read questions and reply. Replies are kept until ${name ?? "synths"} can work again.`,
      loadError:
        "Requests could not be loaded. Check your connection and refresh.",
      emptyPending:
        "Nothing needs your input. When a synth needs a file, a fact or a decision from you, the question appears here.",
      savedAt: (time) => `Saved at ${time}.`,
      readCurrent: "You have read the latest version.",
      readStale: "Changed since you read it.",
      sourceUnavailable: "This file is no longer available to you.",
      closedReason: {
        resolved: "answered and checked",
        superseded: "replaced by a new question",
        withdrawn: "withdrawn",
      },
      event: {
        create: "Question asked",
        respond: "Reply given",
        route: "Recipient changed",
        withdraw: "Question withdrawn",
        assess: "Reply checked",
        decide: "Decision recorded",
        accept: "Outcome accepted",
        edit: "Closed: the assignment was edited",
        cancel: "Closed: the assignment was withdrawn",
        reopen: "Closed: the assignment was reopened",
        changes_requested: "Closed: changes were requested",
        reconcile_mandate: "Checked against the updated brief",
        other: "Updated",
      },
    },
    assignmentCard: {
      title: (name) => `Assignment proposed by ${name}`,
      deadline: "Deadline mentioned",
      note: (name) =>
        `This proposal was made in the Telegram chat with ${name} and is confirmed or discarded there. This message saved and started nothing. A confirmed assignment is on the Assignments tab.`,
      audience: (name) =>
        `Everyone ${name} is shared with will see this assignment, its notes and its results. Files of this conversation named here are copied to the assignment.`,
      audiencePrivate:
        "Files of this conversation named here are copied to the assignment.",
    },
    agentWork: {
      stopPending: (name) => `Stopping ${name}. This can take up to a minute.`,
      stopNothing: (name) =>
        `There is nothing to stop: ${name} has already stopped working on this.`,
      stopFailed: "The work could not be stopped. Try again.",
      reconcileAttempt: "Close this by hand",
      containmentReceipt: (name) =>
        `The change that closed ${name}'s workspace`,
      containmentNotice: (name) =>
        `Use this only if the work stays unresolved. Closing the work records that ${name}'s workspace was closed. The work is not marked done, and ${name} is not started again.`,
      responsibilities: "Responsibilities",
      currentWork: "Current work on this page",
      needsInput: "Needs attention on this page",
      recentOutcomes: "Recent outcomes on this page",
      activate: "Work on this",
      resume: "Resume",
      recoverActivation: "Try starting again",
      execution: (name) => `${name}'s work`,
      openConversation: "Open the assignment's conversation",
      candidate:
        "Completion report awaiting confirmation; not submitted for review.",
      uncertain: (name) =>
        `${name}'s last step did not report back. ${name}'s workspace is being closed safely; this usually takes under a minute.`,
      suggestion: "Suggested follow-up",
      delegateSuggestion: "Prepare delegation",
      attemptStatus: {
        starting: "Starting",
        running: "Working",
        stopping: "Stopping…",
        uncertain: "Checking what happened",
        succeeded: "Finished",
        failed: "Failed",
        cancelled: "Stopped",
        contained: "Interrupted",
        notStarted: "Did not start",
        noResult: "Ended without a result",
      },
      resetResponse: "Reset response for current record",
      replaceUnavailable:
        "Replace the reference list, including removal of unavailable references.",
      title: "Assignments",
      recordsOnly: (name) =>
        `Saving an assignment starts nothing. ${name} starts when someone presses Work on this or Resume.`,
      reviewRequired: "Require human review",
      responsibility: "Responsibility",
      objective: "Objective",
      criteria: "Success criteria",
      priority: "Priority",
      due: "Due (local time; nothing starts by itself)",
      delegate: "Add assignment",
      sharedNotice: (name) =>
        `Everyone ${name} is shared with can see every assignment, with its notes, questions, answers, results and files. Write only what you mean to share.`,
      empty: "No assignments yet.",
      open: "Open",
      blocked: "Blocked",
      submitted: "Ready for review",
      completed: "Completed",
      cancelled: "Cancelled",
      low: "Low",
      normal: "Normal",
      high: "High",
      urgent: "Urgent",
      edit: "Edit assignment",
      save: "Save assignment",
      cancelEdit: "Discard draft",
      cancel: "Withdraw assignment",
      reopen: "Reopen assignment",
      changes_requested: "Request changes",
      reconcile_mandate: "Confirm for the updated brief",
      accept: "Accept outcome statement",
      reconcileNeeded: (name, owner) =>
        `${name}'s brief changed after this assignment was saved. ${owner} has to confirm that the assignment still fits before ${name} can work on it.`,
      reconcileNeededOwnerless: (name) =>
        `${name}'s brief changed after this assignment was saved. Its next owner has to confirm that the assignment still fits before ${name} can work on it.`,
      note: "Note or response",
      input: "Supply factual input",
      decide: "Record the owner's decision",
      inputNotice: (name) =>
        `Information given here does not settle the question or approve a decision, and starts nothing. To let ${name} continue, press Resume.`,
      unchecked:
        "Current contents not checked. References do not certify that a file exists or that its contents were reviewed.",
      acceptUnchecked:
        "I accept the recorded outcome statement, acknowledging unchecked or unavailable file contents.",
      unavailableSource: "Source unavailable",
      sources: "Source references",
      space: "Storage Space",
      path: "Relative file path",
      addSource: "Add reference",
      removeSource: "Remove reference",
      history: "History",
      previous: "Previous page",
      next: "Next page",
      refresh: "Refresh assignments",
      retry: "Retry same request",
      unconfirmed:
        "The request outcome is unconfirmed. Retry the same request to recover its recorded result.",
      progress: "Progress",
      nextAction: "Next action",
      lastActivity: "Last activity",
      acceptedBy: "Accepted by human reviewer",
      reportedComplete: (name) => `${name} reported complete`,
      creator: "Delegated by",
      stop: "Stop",
      stopConfirm: (name) =>
        `Stop ${name} working on this? What ${name} has done so far stays in ${name}'s files, and the assignment stays open so you can press Resume later.`,
      stopNow: "Stop now",
      keepWorking: "Keep working",
      stopped: (person, time) =>
        `Stopped by ${person} at ${time}. Press Resume to continue.`,
      stoppedByEdit: (person) =>
        `Stopped because ${person} edited the assignment. Press Resume to continue with the new version.`,
      stoppedByWithdraw: (person) =>
        `Stopped because ${person} withdrew the assignment.`,
      stoppedByService: (name) =>
        `Stopped because the service was restarted or maintained. What ${name} had done is kept in ${name}'s files. Press Resume to continue.`,
      stoppedPlain: "Stopped. Press Resume to continue.",
      uncertainWaiting: (name) =>
        `${name}'s last step did not report back. ${name}'s workspace will be closed when ${name}'s other work finishes; this assignment can be resumed after that.`,
      attemptFailed: (name, support) =>
        `${name} stopped working on this because of an error. Press Resume to try again; if this keeps happening, ask ${support}.`,
      endedWithoutReport: (name) =>
        `${name} stopped without reporting a result or asking a question on this assignment. What ${name} wrote last is in the conversation. If ${name} asked something there, answer in the conversation or edit the assignment first. Then press Resume.`,
      recoverActivationNote: "This does not start the work a second time.",
      advanced: "Advanced",
      latest: "(latest)",
      manualFirst: (name) =>
        `Pause ${name} and resume ${name} on ${name}'s Settings tab, then return here.`,
      unresolvedAsk: (owner) => `Ask ${owner} to look at this.`,
      unresolvedAskOwnerless: (name) =>
        `Ask an administrator to assign an owner to ${name}.`,
      host: "The service",
      attempt: {
        busy: (name, action) =>
          `Too much is running at once, so ${name} could not start. Press ${action} again in a minute.`,
        runLimit: (name, action) =>
          `${name} is already working on two things. Press ${action} when one of them finishes.`,
        restarting: (name, action) =>
          `${name} has to restart. Press ${action} again in a few minutes.`,
        startingElsewhere: (name, action) =>
          `${name} is starting for other work. Press ${action} again in a moment.`,
        startFailed: (name, action, support) =>
          `${name}'s workspace could not start, so no work was done. Press ${action} to try again; if this keeps happening, ask ${support}.`,
      },
      workLimit: {
        one: "Another assignment is running, and only one can run at a time here. You can start this one when the other finishes.",
        many: (count) =>
          `${count} assignments are running, the most that can run at once here. You can start this one when one of them finishes.`,
        which: (agent, objective, time, person) =>
          `${agent} is working on “${objective}”, started at ${time} by ${person}.`,
        starting: (agent) => `${agent} is starting an assignment.`,
        free: (name) => `A place is free. ${name} can start now.`,
      },
      event: {
        delegate: "Assignment saved",
        activate: "Work started",
        progress: "Progress reported",
        outcome: "Completion reported",
        request_input: "Asked for input",
        revise_input: "Question changed",
        assess_input: "Reply checked",
        suggest: "Follow-up suggested",
        derive: "Follow-up assignment created",
        derived: "Created from another assignment",
        human_response: "Reply given",
        request_route: "Question sent to someone else",
        request_withdraw: "Question withdrawn",
        input: "Information given",
        decide: "Decision recorded",
        accept: "Outcome accepted",
        edit: "Assignment edited",
        cancel: "Assignment withdrawn",
        reopen: "Assignment reopened",
        changes_requested: "Changes requested",
        reconcile_mandate: "Checked against the updated brief",
        reconcile_attempt: "Closed by hand",
        stop: "Stop requested",
        attempt_settled: "Work ended",
        attempt_uncertain: "Work ended without confirmation",
        attempt_contained: "Interrupted",
        other: "Updated",
      },
      contained: {
        containerAbsent: (name) =>
          `${name}'s workspace stopped unexpectedly while ${name} was working on this.`,
        runOrphaned: (name) =>
          `The service restarted while ${name} was working on this.`,
        runNeverStarted: (name) =>
          `The request to start ${name} was not completed. Nothing was changed.`,
        startFailed: (name, support) =>
          `${name}'s workspace could not start, so no work was done. Press Resume to try again; if this keeps happening, ask ${support}.`,
        outcomeUncertain: (name) =>
          `${name}'s last step did not report back, so ${name}'s workspace was closed to keep the files safe. Check the files before you continue.`,
        idle: (name) =>
          `${name} did not finish this, and ${name}'s workspace closed after a period without activity.`,
        lifecycle: (name) =>
          `${name}'s owner paused ${name} or changed its brief while ${name} was working on this, which stopped this work.`,
        storageRecovery: (name) =>
          `${name}'s workspace closed during this assignment. Check the files before continuing.`,
        operator: (name, provider) =>
          `${name}'s workspace was closed for maintenance${provider ? ` by ${provider}` : ""} while ${provider ? name : "it"} was working on this.`,
        hostReplaced: (name) =>
          `The service moved to a new server while ${name} was working on this. ${name}'s files are as of the last backup; check the files before you continue.`,
        unknown: (name) => `${name}'s work on this was interrupted.`,
        kept: (name) =>
          `What ${name} had done is kept in ${name}'s files; nothing was submitted for review.`,
        candidate: (name) =>
          `${name} had written a completion report before this happened; the report was not submitted. Press Resume so ${name} can check the work and report again.`,
      },
    },
    sandboxNetwork: {
      title: "A site is blocked",
      blocked: (name, host, minutes, provider) =>
        `${name} tried to reach ${host}, which is not on the list of sites allowed here. Allow ${host} for ${minutes} minutes for all of ${name}'s conversations and assignments, or keep ${host} blocked. ${provider ? `The permanent list is set by ${provider}.` : "To have a site allowed for good, ask an administrator."}`,
      neverAllowed:
        "Addresses inside the company network can never be allowed.",
      allow: (minutes) => `Allow for ${minutes} minutes`,
      keepBlocked: "Keep blocked",
      allowed: (host, minutes, name) =>
        `${host} is allowed for ${minutes} minutes. Ask ${name} to try again, or press Resume on an assignment that needed ${host}.`,
      kept: (host) => `${host} stays blocked.`,
      managersOnly: (name) => `Only ${name}'s owner can allow a site.`,
      deniedAsk: (name, host, owner, support) =>
        `${name} could not reach ${host}, which is not on the list of sites allowed here. Ask ${owner} to allow ${host} for a short time, or ask ${support ?? "an administrator"} to have ${host} added to the list.`,
      deniedAskOwnerless: (name, host, support) =>
        `${name} could not reach ${host}, which is not on the list of sites allowed here. Ask an administrator to assign an owner to ${name}, or ${support ? `ask ${support} ` : ""}to have ${host} added to the list.`,
      denied: (name, host, provider) =>
        `${name} could not reach ${host}, which is not on the list of sites allowed here. To allow ${host} for a short time, ask ${name} to reach ${host} in a conversation of your own and allow the site when asked. Then ask ${name} to try again, or, for an assignment that has ended, press Resume. ${provider ? `The permanent list is set by ${provider}.` : "To have a site allowed for good, ask an administrator."}`,
    },
    agentInstances: {
      connections: {
        heading: "Company connections",
        intro: (name) =>
          `Switch on a company connection to let ${name} use it in every conversation and assignment. It acts with the company's account.`,
        adminControl:
          "An administrator controls where each connection points and which account it uses. The administrator can change both at any time.",
        empty:
          "Your company has no connections yet. An administrator can add one in Settings under Connections.",
        loadFailed: "Could not load the current connections.",
        writeFailed:
          "Could not confirm the change. Check the current connection before trying again.",
        giveTitle: (name, connection) => `Switch on ${connection} for ${name}?`,
        giveScope: (name) =>
          `${name} can use this connection without asking anyone first in conversations, assignments and work started by an approved package. It can also use the connection to prepare the final reply for an unattended large job.`,
        giveData: (name) =>
          `Anything ${name} can read can be sent to the service, including its conversations, attachments, files and the Company shared folder. It can act on someone’s request or on what it reads, including information returned by people outside your company. You choose who it is shared with and which connections it has. The outside service controls what it returns.`,
        giveAccount:
          "The service sees the account configured for the connection, whoever asked. An administrator can change the service or account at any time.",
        brief: (name) =>
          `Use the brief to guide ${name}. The brief cannot enforce which actions the connection takes.`,
        members: (count, name) =>
          `${count} ${count === 1 ? "person" : "people"} can talk to ${name} and ask it to use this connection.`,
        give: "Switch on",
        changed:
          "The connection or the people it is shared with changed. Close this dialog and review the current details.",
        givenBy: (person, date) => `Switched on by ${person}, ${date}`,
        givenOn: (date) => `Switched on, ${date}`,
        unsupported: "This connection cannot be switched on.",
        active: (name, names) =>
          `When you send a message here, ${name} can use: ${names}. What you write or attach can be sent there.`,
        disclosure: (name) =>
          `${name} uses these connections without asking anyone first. Anything in ${name}'s library may be sent through them too.`,
        packageOrigin: (source, person) => `Started by ${source} for ${person}`,
        credentialReserved:
          "Cannot be switched on because it is reserved for one synth.",
        reasons: {
          "needs-reconnect": (name) =>
            `Needs reconnecting. ${name} cannot use it until an administrator reconnects it in Settings > Connections.`,
          "no-longer-offered": (name) =>
            `Not available right now, so ${name} cannot use it. An administrator can see why in Settings > Connections.`,

          "switched-off": "Switched off by an administrator.",
          "not-remote":
            "Cannot be switched on because it starts a program instead of reaching a service.",
          "per-person-credentials":
            "Cannot be switched on because it uses each person's own credentials.",
          "per-request-credentials":
            "Cannot be switched on because it takes credentials from each request.",
          "agent-credential":
            "Cannot be switched on because your provider reserved it for one synth.",
          "long-running":
            "Cannot be switched on because it runs long tasks in the background.",
          ambiguous:
            "This connection shares an identity with another. An administrator needs to remove one and add it again.",
        },
      },
      welcome: {
        title: (name) => `${name} is ready`,
        body: "It keeps files and a memory from one conversation to the next. It can read Company shared.",
        onlyYouOwn: "So far only you can use it.",
        shareLater: "You can share it now or later.",
        sharedHere: (count) =>
          count === 1
            ? "Shared with 1 person."
            : `Shared with ${count} people.`,
        addHereHelp:
          "To bring one of them into this conversation, add them here. They then see all of it.",
        prefilled:
          "A first message is ready in the message box. Nothing is sent until you press Send.",
        firstMessage: (name) =>
          `Hello ${name}. Please give a short introduction: the role, the kind of work to ask for, and how to hand over files.`,
        tipFiles: (name) => `Attach a file to give it to ${name}.`,
        tipWork: "Give it an assignment on its Assignments tab.",
      },
      chat: { alsoWorking: "Also working on something else" },
      busy: (name) =>
        `Too much is running at once, so ${name} could not start. Send your message again in a minute.`,
      conversationLimit: (name) =>
        `${name} is already working on two things. Send your message again when one of them finishes.`,
      restarting: (name) =>
        `${name} has to restart and waits for other work to finish. Send your message again in a few minutes.`,
      startingElsewhere: (name) =>
        `${name} is starting for other work. Send your message again in a moment.`,
      interruptedByManager: (name) =>
        `${name}'s owner changed ${name}'s settings, which restarted ${name}'s workspace and stopped this reply. Nothing saved in ${name}'s files was lost. Send your message again to continue.`,
      commandOutcomeUnknown: (name) =>
        `Work in ${name}'s workspace was interrupted. A command may already have taken effect. Check its saved files or the service it used before running it again.`,
      interruptedByRecovery: (name) =>
        `${name}'s workspace closed during this reply. Check the files before continuing.`,
      interrupted: (name) =>
        `${name}'s workspace was restarted, which stopped this reply. Send your message again.`,
      interruptedByService:
        "The service was restarted, which stopped this reply. Send your message again.",
      files: {
        recovery: {
          reader: (name, owner) =>
            `${name}'s files are waiting for a change to be settled. If this does not clear, ask ${owner}.`,
          readerOwnerless: (name) =>
            `${name}'s files are waiting for a change to be settled. If this does not clear, ask an administrator to assign an owner to ${name}.`,
          otherConversation:
            "A file change in a conversation you are not in did not finish. You can accept the files as they are.",
          pending: (name) =>
            `A change to ${name}'s files is still pending. New work that needs these files may have to wait.`,
          save: (path) => `Unfinished: saving ${path}`,
          folder: (path) => `Unfinished: making the folder ${path}`,
          remove: (path) => `Unfinished: deleting ${path}`,
          copy: (path) => `Unfinished: copying a file to ${path}`,
          accept: "Accept the files as they are",
          confirm: (name) =>
            `${product} cannot confirm whether this change happened. Accepting stops what ${name} is doing now and keeps the files as they are. A running program stops and may leave a file unfinished. A reply already in progress may still arrive. For an assignment, check its status before continuing.`,
          acknowledge: "I understand that the file change may be unfinished.",
          settled:
            "The service settled this file change. Check the files before continuing.",
          unknown: "The result of this change could not be confirmed.",
        },
        drop: (name) => `Drop files here to give them to ${name}`,
        choose: "Choose files",
        newFolder: "New folder",
        folderName: "Folder name",
        newName: "New name",
        move: "Move",
        moveTo: "Folder to move it to (empty for the top level)",
        deleteConfirm: (file) => `Delete ${file}? This cannot be undone.`,
        uploading: (percent) => `Uploading… ${percent}%`,
        saved: (name) => `Saved in ${name}'s files`,
        savedAs: (file) => `Saved as ${file}`,
        refused: (file) => `${file} could not be saved. Try again.`,
        noAccess: (name) => `You can no longer give files to ${name}.`,
        tooLarge: (file, max) =>
          `${file} is larger than ${max}, the most one file can be.`,
        listFailed: (name) => `${name}'s files could not be loaded. Refresh.`,
        listLive: (name) =>
          `${name} is working; files may change while you look.`,
        invalidName: "That name cannot be used.",
        reserved: (name) => `That folder is kept for ${name}'s own tools.`,
        nameTaken: "Something with that name already exists here.",
        fileChanged:
          "This file changed after you opened it. Reload it; your text stays here.",
        folderNotEmpty: "Empty this folder before deleting it.",
        notFound: "That file or folder is no longer there. Refresh the list.",
        actionFailed: "That did not work. Try again.",
        checkAgain: "Check again",
        checkingChange: (file) =>
          `${product} did not answer. The outcome for ${file} is unknown. Checking again…`,
        pendingChange: "This change is still being checked.",
        missingChange: "No result is recorded yet.",
        unavailableCheck: "The result is currently unavailable.",
        deniedCheck: "You no longer have access to check this change.",
        unconfirmedChange: `${product} could not confirm whether this change was made. Look at the file before you try again.`,
        unconfirmedUpload: (file, name) =>
          `${product} could not confirm whether ${file} was saved. Ask ${name} whether it has the file before you attach it again.`,
        completedChange: "The change was completed.",
      },
      memoryTooLarge:
        "That is too large for a memory import. Paste the text of a file made with Export memory.",
      memoryInvalid:
        "That is not a memory export. Paste the text of a file made with Export memory.",
      create: {
        nameInvalid: "Use a name of 1 to 128 characters.",
        roleBlank: "Blank brief",
        roleBlankDescription: "Describe the role yourself.",
        rolesFailed:
          "The ready-made roles could not be loaded. Describe the role below, or try again.",
        replaceBrief: "Replace the brief you edited?",
        keepBrief: "Keep your brief",
        useRoleBrief: "Use the example's brief",
        briefPlaceholder:
          "Describe the role in a few sentences: what to do, what to keep, and when to ask a person.",
        briefTooLong: "The brief is too long. Keep it to 65,536 characters.",
        slow: "This is taking longer than usual. Keep this page open.",
        briefFailed: "The brief could not be saved. Try again.",
      },
      filesBusy: (name) =>
        `${name}'s files are being changed right now and cannot be used. Try again in a few minutes.`,
      group: { unfinished: "Not finished" },
      unfinished: (name) => `Setting up ${name} did not finish.`,
      finishSetup: "Finish setting up",
      remove: "Remove",
      unfinishedElsewhere: (name) =>
        `To finish, use the browser in which ${name} was created. Otherwise remove ${name} and create it again. An unfinished synth is removed after 24 hours.`,
      unfinishedCompleted: (name) =>
        `${name} has been set up in the meantime, so nothing was removed.`,
      access: {
        add: "Add a colleague",
        searchHint: "Type the beginning of your colleague's email address.",
        noResults: "No colleague matches.",
        searchHintName:
          "Type the beginning of your colleague's name or email address.",
        noNameMatch:
          "No colleague matches. Try the beginning of their email address.",
        searchHintFull:
          "Type your colleague's full email address, then press Find.",
        find: "Find",
        notFoundFull:
          "No one at your company has an account with that email address. Check the spelling, or ask an administrator to add the person.",
        searchFailed: "The search did not work. Try again.",
      },
      interrupt: {
        title: (name) => `${name} is working right now`,
        body: (change, name, list) =>
          `${change} restarts ${name}'s workspace, which would stop what ${name} is doing now: ${list}. Files already saved in ${name}'s files are kept.`,
        bodyUnknown: (change, name) =>
          `${change} restarts ${name}'s workspace, which would stop what ${name} is doing now. Files already saved in ${name}'s files are kept.`,
        adopt: "Saving the brief",
        memory: "Changing the memory setting",
        work: (objective) => `the assignment “${objective}”`,
        wait: (name) => `Apply when ${name} is idle`,
        now: "Stop the work and apply now",
        pending: (name) =>
          `This change will apply when ${name} is idle. Keep this page open.`,
      },
      lifecycleAction: {
        suspend: "Pause",
        restore: "Resume",
        delete: "Delete",
        adopt: "Brief applied",
      },
      conversations: {
        with: (person) => `with ${person}`,
        untitled: "Untitled conversation",
        running: "Working",
        loadFailed: "Conversations could not be loaded. Refresh to try again.",
      },
      marker: { ai: "AI" },
      state: {
        working: "Working now",
        idle: "Idle",
        lastActive: (time) => `last active ${time}`,
        neverUsed: "not used yet",
        paused: "Paused",
        unfinished: "Not finished",
        unavailable: "Cannot work right now",
        changing: "Change in progress",
      },
      notFound: "This synth is not available to you.",
      backToList: "Back to Synths",
      tabs: {
        conversations: "Conversations",
        files: "Files",
        work: "Assignments",
        settings: "Settings",
      },
      settings: {
        renamed: "Renamed.",
        briefNote: (name) =>
          `Saving the brief stops what ${name} is doing now; the next message starts it again. Open assignments then wait until you confirm them on the Assignments tab.`,
        briefApplied: "The brief was saved.",
        runningNow: (name) => `${name} is working right now. That work stops.`,
        deleteUnverified: (name, provider) =>
          `${name}'s files could not be checked, so they cannot be removed now; ${provider ? `${provider} can remove them later` : "they can be removed later"}. ${name} will be deleted and will no longer count toward the number allowed.`,
        deleting: (name) => `Deleting ${name}…`,
        abandonConfirm: (name) =>
          `Give up this change? ${name} stays as before the change.`,
        abandonRefused:
          "The change could not be given up yet. Press Try again.",
      },
      administratorSupport: "an administrator",
      providerFallback: "your service provider",
      unavailable: {
        serverNotReady: "The server is not yet set up to run synths safely.",
        serverCheckFailed:
          "Synths cannot start right now: a safety check on the server failed. Their files are kept.",
        agentsPaused: (provider) =>
          provider ? `Synths are paused by ${provider}.` : "Synths are paused.",
        serverMoved: (name, provider) =>
          `${name} cannot work yet: the service moved to a new server, and ${provider ? `${provider} has to confirm the move` : "the move is not confirmed yet"}. ${name}'s files are kept.`,
        filesUnchecked: (name) =>
          `${name}'s files did not pass the safety check, so ${name} cannot work. The files are kept. Nothing else is affected.`,
        agentsWait: "Synths cannot work until then.",
        diskTooSmall: (provider) =>
          `Files are not available right now: the storage of this deployment is smaller than what is set for it. ${storageWait(provider)}`,
        storageMissing: (provider) =>
          `Files are not available right now: the storage has not been set up. ${storageWait(provider)}`,
        storageUnreadable: (provider) =>
          `Files are not available right now: the storage could not be read. Everything in it is kept. ${storageWait(provider)}`,
        serverNotReadyFiles: (provider) =>
          `Files are not available right now: the server is not yet set up to keep files safely. ${storageWait(provider)}`,
        serverCheckFailedFiles: (provider) =>
          `Files are not available right now: a safety check on the server failed. Every file is kept. ${storageWait(provider)}`,
        next: (provider) => `Ask ${provider} to fix this.`,
        reference: (code) => `Reference for support: ${code}`,
        askAdmin: "Ask an administrator.",
      },
      unconfirmed:
        "It is not confirmed that the change was saved. Press Try again; nothing is done twice.",
      abandon: "Give up this change",
      abandoned: "An earlier change was given up. Nothing was changed.",

      name: "Name",
      start: "New conversation",
      home: "Open files",
      rename: "Rename",
      delete: "Delete",
      pending: (name) =>
        `This change is not finished: it is not yet confirmed that ${name}'s workspace is closed. ${name} cannot work until the change is finished.`,
      retry: "Try again",
      refresh: "Refresh",
      loading: "Loading…",
      more: "Load more",
      memory: (name) => `What ${name} remembers`,
      memoryNotice: (name) =>
        `What ${name} has learned from all its conversations and assignments. Only you see it. ${name} may use it in any conversation or assignment.`,
      fact: "New fact",
      addFact: "Add fact",
      removeFact: "Remove fact",
      clearMemory: "Clear memory",
      exportMemory: "Export memory",
      importMemory: "Import memory",
      replaceMemory: "Replace memory",
      confirmMemory: (name) =>
        `This changes everything ${name} remembers and cannot be undone.`,
      operationError: "That did not work. Refresh the page, then try again.",
      memoryUnavailable: (name) =>
        `${name}'s memory cannot be shown right now.`,
    },
    synths: {
      privateNotice: (name) =>
        `Only you can use ${name}. It can never be shared.`,
      memoryNotice: (name, owner) =>
        `${name} remembers what it learns in every conversation and assignment, and may use it with anyone it is shared with, now or later. ${owner} can see and change what it remembers.`,
      memoryNoticeForOwner: (name) =>
        `${name} remembers what it learns in every conversation and assignment, and may use it with anyone it is shared with, now or later. You can see and change what it remembers.`,
      memoryNoticeOwnerless: (name) =>
        `${name} remembers what it learns in every conversation and assignment, and may use it with anyone it is shared with, now or later. Its next owner will be able to see what it remembers.`,
      avatar: { label: "Synth" },
      sharing: { private: "Private", shared: "Shared" },
      firstOffer: {
        question: "Do you ask for this kind of thing often?",
        description:
          "A synth is an AI colleague with a name, a brief, a memory and its own files. It remembers from one conversation to the next.",
        create: "Create a synth",
        dismiss: "Not now",
      },
      list: {
        title: "Synths",
        description:
          "A synth is an AI colleague with a name, a brief, a memory and its own files. When you create one, you choose whether only you will use it or you will share it with colleagues.",
        new: "New synth",
        mine: "Mine",
        shared: "Shared with me",
        allowance: (mine, perUser) =>
          `You own ${mine} of the ${perUser} synths each person can own.`,
        overAllowance: (mine, perUser) =>
          `You own ${mine} synths, more than the ${perUser} each person can own now. You keep them all, but you cannot create one or receive one by hand-over until you own fewer than ${perUser}.`,
        limitUnfinished: (name) =>
          `Setting up ${name} did not finish, and ${name} counts as one of your synths. Finish or remove ${name} under “Not finished” first.`,
        mineEmpty:
          "You own no synth yet. Create one for yourself alone, or one to share with the colleagues who should use it.",
        sharedEmpty:
          "No synth is shared with you yet. When a colleague shares one with you, it appears here.",
        failed: "Your synths could not be loaded.",
        retry: "Try again",
        loading: "Loading your synths",
        support: "Service and support:",
        unavailableHelp: (provider) =>
          `${provider} can say why, and when they will be.`,
        askAdministrator: "Ask an administrator.",
        noStorageMember:
          "No synth can be created right now: the storage for a new synth is not ready. If a synth was deleted a moment ago, try again in a few minutes. Otherwise ask an administrator.",
        paused: "Synths are paused.",
        pausedHelp: (provider) =>
          `Your synths and their files are kept. Nobody can send a synth a message or start an assignment until ${provider} resumes them.`,
        pausedHelpMember:
          "Your synths and their files are kept. Nobody can send a synth a message or start an assignment until they are resumed. Ask an administrator.",
        deleted: (name) => `${name} was deleted.`,
        filesClearing:
          " Its files are still being cleared; this takes a few minutes and needs nothing from you.",
        companyLink: (inUse, allowed, ownerless) =>
          `All synths here: ${inUse} of ${allowed} in use, ${ownerless} without an owner`,
        companyOpen: "Open",
      },
      card: {
        sharedWith: (count) =>
          count === 1 ? "Shared with 1 person" : `Shared with ${count} people`,
        owner: (owner) => `Owner: ${owner}`,
        noOwner: "No owner",
        sharedBy: (person, date) => `Shared with you by ${person}, ${date}`,
        handedBy: (person, date) => `${person} handed this to you, ${date}`,
        assignedBy: (person, date) => `${person} made you the owner, ${date}`,
        assignedByProvider: (provider, date) =>
          `${provider} made you the owner, ${date}`,
        assignedWithoutActor: (date) => `You were made the owner, ${date}`,
        new: "New",
        paused: "Paused",
        working: "Working now",
      },
      select: {
        count: (count) => `${count} selected`,
        share: "Share",
        start: "Share several",
        title: "Choose the synths to share",
        description:
          "You add or remove people for all the synths you tick, in one step.",
        privateCard: "A private synth cannot be shared.",
        none: "Tick at least one synth first.",
        cancel: "Cancel",
        tooMany: "You can select at most 100 synths at once.",
      },
      share: {
        titleOne: (name) => `Share ${name}`,
        titleMany: (count) =>
          count === 1 ? "Share 1 synth" : `Share ${count} synths`,
        add: "Add people",
        remove: "Remove people",
        onSome: (count, total) => `on ${count} of the ${total} selected synths`,
        alreadyShared: "Already shared with",
        chosen: "Chosen",
        chooseOne: "Choose at least one colleague first.",
        chooseMany: "Choose a colleague to add, or tick a person to remove.",
        shareOnePerson: "Share with 1 person",
        sharePeople: (count) => `Share with ${count} people`,
        takeOff: (person) => `Take ${person} off the list`,
        givesOne: (name) =>
          `The people you add can talk to ${name}, open its library and see its assignments. They cannot read your conversations, and you cannot read theirs. Sharing gives ${name} none of their files.`,
        failedOne: (name) => `${name} could not be shared. Try again.`,
        failedMany: "The sharing could not be changed. Try again.",
        sharedTitle: "Shared",
        changedTitle: "Sharing changed",
        sharedCount: (name, count) =>
          count === 1
            ? `${name} is now shared with 1 more person.`
            : `${name} is now shared with ${count} more people.`,
        tooManyPeople: "You can add or remove at most 50 people at once.",
        gives:
          "The people you add can talk to these synths, open their library and see their assignments. They cannot read your conversations, and you cannot read theirs. Sharing gives the synths none of their files.",
        removes:
          "People you remove can no longer open these synths, their conversations with them, or the files of those conversations. A reply running for them stops. If you share again later, their conversations come back.",
        apply: "Apply",
        done: "Done",
        result: {
          added: "Shared",
          alreadyShared: "Was already shared with",
          removed: "Removed",
          notShared: "Was not shared with",
        },
      },
      create: {
        name: "Name",
        namePlaceholder: "For example: Reporting analyst",
        nameHelp: "The name people see wherever this synth appears.",
        brief: "Brief",
        introduction:
          "A synth is an AI colleague with a name, a brief, a memory and its own files.",
        briefOptional: "(you can leave it empty)",
        briefPurpose:
          "Its standing instructions: what it is responsible for and how it works.",
        briefHelp:
          "The brief also guides what the synth remembers. A line that only says not to pass something on does not keep the synth from remembering it. If you want something not remembered, say so in the brief. You can change the brief later.",
        examples: "Start from an example",
        exampleNamed: (name) => `Example: ${name}`,
        examplesHelp: "An example fills the brief. You can change every word.",
        replaceHelp:
          "The example's brief takes the place of what you wrote. What you wrote is not kept.",
        nameRequired: "Type a name for this synth.",
        sharingRequired: "Choose who will use it.",
        leaveTitle: "Leave without creating the synth?",
        leaveHelp: "What you typed is not kept.",
        keepEditing: "Keep editing",
        leave: "Leave",
        refused: (name) => `${name} was not created.`,
        kept: "What you typed is kept here.",
        sharing: {
          label: "Who will use it?",
          private: {
            label: "Only me",
            help: "A private synth. Only you can ever use it. It can never be shared or handed to someone else.",
          },
          shared: {
            label: "Me and colleagues",
            help: "A shared synth. You choose the colleagues once it is created, and can change them at any time. It remembers what it learns from everyone and may use it with any of them. An administrator sees its name and owner and can change its owner. It can never be made private.",
          },
          permanent: "You cannot change this later.",
        },
        briefSuggestion:
          "Keep to yourself what a person tells you about themselves or about a colleague, unless they would clearly expect you to pass it on.",
        briefSuggestionHelp:
          "The first sentence is a suggestion: keep it, change it or delete it. The synth follows what its brief says about what to keep to itself. It is an instruction, not a lock.",
        filesNote:
          "A new synth gets none of your files. You attach the ones it needs.",
        submit: "Create synth",
        progress: (name) => `Creating ${name}…`,
        lost: (name) =>
          `It is not confirmed that ${name} was created. Press Try again; a second one is not created.`,
        failed: (name) => `${name} could not be created. Try again.`,
        noConversation: (name) =>
          `${name} was created. A first conversation could not be opened; press New conversation to try again.`,
      },
      page: {
        youOwn: "You own this synth",
        pausedTitle: (name) => `${name} is paused.`,
        pausedOwnerHelp:
          "Nobody can talk to it or start its assignments until you resume it.",
        pausedReaderHelp: (owner) =>
          `You can read your conversations, the library and the assignments, but nobody can send messages until ${owner} resumes it.`,
        resumed: (name) => `${name} is working again.`,
        created: (name) => `${name} was created.`,
        createdHelp:
          "A first conversation could not be opened; press New conversation to try again.",
        pausedNotice: (name) =>
          `${name} is paused. Resume it on the Settings tab.`,
        pausedNoticeOther: (name, owner) =>
          `${name} is paused. You can read your conversations, the library and the assignments, but nobody can send messages until ${owner} resumes it.`,
        pausedNoticeOtherOwnerless: (name) =>
          `${name} is paused and has no owner. It stays paused until an administrator assigns an owner who resumes it.`,
      },
      header: {
        handedOver: (actor, name, owner, date) =>
          `${actor} handed ${name} to ${owner} on ${date}.`,
        ownerSet: (actor, owner, date) =>
          `${actor} made ${owner} the owner on ${date}.`,
        ownerSetSelf: (owner, date) =>
          `${owner} made themselves the owner on ${date}.`,
        ownerSetWithoutActor: (owner, date) =>
          `${owner} was made the owner on ${date}.`,
        handedOverWithoutActor: (name, owner, date) =>
          `${name} was handed to ${owner} on ${date}.`,
      },
      conversations: {
        note: "You see the conversations you are in. Only the people in a conversation can read it.",
        people: (person, others) =>
          person === null
            ? "You"
            : others <= 0
              ? `You and ${person}`
              : `You, ${person} and ${others === 1 ? "1 other" : `${others} others`}`,
        empty: (name) => `You have no conversations with ${name} yet.`,
      },
      settings: {
        memorySwitch: (name) => `${name} remembers between conversations`,
        memorySwitchHelp: (name) =>
          `When this is off, ${name} neither learns nor uses what it remembered. What it remembered is kept until you clear it. Changing this stops what ${name} is doing now; the next message starts it again.`,
        saveBrief: "Save brief",
        briefKeepHelp: (name) =>
          `${name} follows what this brief says about what to keep to itself. It is an instruction, not a lock.`,
      },
      private: {
        note: "This is a private synth. Only you can use it. It cannot be shared or handed to someone else.",
      },
      pause: {
        button: "Pause",
        title: (name) => `Pause ${name}?`,
        resume: "Resume",
      },
      people: {
        heading: "Shared with",
        ownerTag: "Owner",
        readOnly: (owner, name) =>
          `Only ${owner} can change who ${name} is shared with.`,
        readOnlyOwnerless: (name) =>
          `Nobody can change who ${name} is shared with until an administrator assigns an owner.`,
        remove: "Remove",
        removeTitle: (person, name) => `Remove ${person} from ${name}?`,
        panelTitle: "People in this conversation",
        started: "Started this conversation",
        addedBy: (person, date) => `Added by ${person}, ${date}`,
        since: (date) => `In this conversation since ${date}`,
        add: "Add a person",
        addHint: (name) => `You can add only people ${name} is shared with.`,
        addNone: (name) =>
          `Everyone ${name} is shared with is already in this conversation.`,
        nobodyCanUse: (name) => `Nobody else can use ${name} yet.`,
        shareFirst: (name) =>
          `To add a colleague to this conversation, first share ${name} with them.`,
        shareThis: "Share this synth",
        shareSomeoneElse: "Share it with someone else",
        onlyOwnerCanShare: (owner, name) =>
          `Only ${owner} can share ${name} with more people.`,
        ownerlessCannotShare: (name) =>
          `Nobody can share ${name} with more people until an administrator assigns an owner.`,
        back: "Back",
        addTitle: "Add to this conversation?",
        addWarning: (person) =>
          `${person} will see this whole conversation from its start, and all its files, and can write here too. Everyone in the conversation will see that you added them.`,
        cannotUndo: "This cannot be undone:",
        cannotUndoHelp: "nobody can remove another person from a conversation.",
        addSubmit: "Add to this conversation",
        addFailed: (person) => `${person} could not be added.`,
        cannotAdd: (person) => `${person} cannot be added:`,
        addRetry: "Try again.",
        backToList: "Back to the list",
        added: (person) => `${person} was added.`,
        addedHelp: "They can read this whole conversation and write in it.",
        addOneHere: "Add one of them here",
        telegramOnly: (name) =>
          `A conversation held on Telegram stays between one person and ${name}.`,
      },
      ownerless: {
        title: (name, date) => `${name} has had no owner since ${date}.`,
        detail:
          "You can keep talking to it and using its library. Nothing about it can change, and its assignments' questions wait, until an administrator assigns an owner.",
      },
      handOver: {
        button: "Hand over",
        title: (name) => `Hand over ${name}`,
        choose: (name) => `Who will own ${name}?`,
        getsBeforeUpgrade: (person) =>
          `${person} also gets the folder “Before the upgrade”, and you can no longer open it.`,
        done: (name, person) => `${name} now belongs to ${person}.`,
      },
      conversation: {
        added: (adder, person) => `${adder} added ${person}`,
        paused: (name) => `${name} is paused.`,
        pausedWithoutOwner: (name) => `${name} is paused and has no owner.`,
        pausedOwnerHelp:
          "Nobody can talk to it or start its assignments until you resume it.",
        pausedReaderHelp: (owner) =>
          `You can read your conversations, the library and the assignments, but nobody can send messages until ${owner} resumes it.`,
        pausedWithoutOwnerHelp:
          "It stays paused until an administrator assigns an owner who resumes it.",
        removeFromList: "Remove from my list",
        removeTitle: "Remove this conversation from your list?",
        removeBody:
          "It disappears from your lists. You can come back only if someone in it adds you again.",
        removeBodyLast:
          "You are the only person in this conversation, so it and its files are deleted. This cannot be undone. Files saved to the library stay.",
        removeBusy:
          "Something is still in progress in this conversation, so nothing was changed. Try again when it has finished.",
        privacy: (name) =>
          `Only the people in this conversation can read it. ${name} remembers what it learns here and may use it with anyone it is shared with, now or later.`,
        unavailable: "This conversation is not available to you any more.",
        assignment:
          "This is the record of an assignment, and nobody writes here. To work on the assignment, use the Assignments tab.",
        usedCompany: (connection) => `Used ${connection}, a company connection`,
      },
      files: {
        conversationTitle: "This conversation's files",
        conversationNote: (name) =>
          `Only the people in this conversation can open these files. ${name} itself can read all its files, and could pass on what is in them if someone asks it to.`,
        conversationEmpty: (name) =>
          `No files yet. Attach one, or ask ${name} to make one.`,
        saveToLibrary: "Save to library",
        libraryUnavailable: (file) =>
          `Couldn't save ${file} to the library right now.`,
        saveTitle: (file, name) => `Save ${file} to ${name}'s library?`,
        saveBody: (name) =>
          `Everyone ${name} is shared with will be able to open it. The library keeps its own copy, which stays when the original is deleted.`,
        saved: (file) => `Saved to the library as ${file}.`,
        savedBySynth: (name, file) => `${name} saved ${file} to the library.`,
        deleteTitle: (file) => `Delete ${file}?`,
        deleteBody: "This cannot be undone. A copy saved to the library stays.",
        copyToMyFiles: "Copy to My files",
        beforeUpgrade: "Before the upgrade",
        beforeUpgradeNote: (name) =>
          `These are ${name}'s files from before the upgrade. Only you can open them. Save to the library what everyone ${name} is shared with should have, then delete the rest.`,
        beforeUpgradeNotePrivate: (name) =>
          `These are ${name}'s files from before the upgrade. Save to the library what you want to keep, then delete the rest.`,
        beforeUpgradeDeleteBody:
          "This deletes it for good, with everything in it if it is a folder. Old conversations that showed it can no longer open it. A copy saved to the library stays.",
      },
      library: {
        switch: "Library",
        myConversations: "My conversations",
        note: (name) =>
          `${name}'s library. Everyone ${name} is shared with can open these files.`,
        ownerNote:
          "Only you can add, rename, move or delete files here. Anyone in a conversation can save a file to the library, and can delete a file they saved.",
        savedFromConversation: (person, date) =>
          `Saved by ${person} from a conversation, ${date}`,
        savedFromAssignment: (person, date) =>
          `Saved by ${person} from an assignment, ${date}`,
        addedBy: (person, date) => `Added by ${person}, ${date}`,
        madeBy: (name, date) => `Made by ${name}, ${date}`,
        savedFromBeforeUpgrade: (person, date) =>
          `Saved by ${person} from before the upgrade, ${date}`,
        empty:
          "The library is empty. Files saved from conversations and assignments appear here.",
        copyToConversation: "Copy to a conversation",
        conversationsNote: (name) =>
          `Files of the conversations you are in. Only the people in each conversation can open its files. ${name} itself can read all its files, and could pass on what is in them if someone asks it to.`,
      },
      work: {
        privateAttempt:
          "This work was done in a conversation before assignments had their own. Only the people in that conversation can open it.",
        sourceBeforeUpgrade: (owner) =>
          `This file is from before the upgrade. Ask ${owner} to save it to the library.`,
        sourceBeforeUpgradeOwnerless: (name) =>
          `This file is from before the upgrade. Only ${name}'s next owner can open it and save it to the library.`,
      },
      connections: {
        companyReadOnly: (name, owner, names) =>
          `Company connections ${name} uses, switched on by ${owner}: ${names}.`,
        companyReadOnlyOwnerless: (name, names) =>
          `Company connections ${name} uses: ${names}.`,
        companyNone: (name) => `${name} uses no company connections.`,
        callRefused: {
          noLongerOffered: (connection) =>
            `${connection} was not used: this service is not available here right now.`,
          busy: (connection) =>
            `${connection} was not used: the connection was being renewed and the wait ran out, so nothing was sent. Try again in a moment.`,
          toolNotOffered: (connection) =>
            `${connection} was not used: it does not offer that action.`,

          changed: (connection) =>
            `${connection} was not used: an administrator switched it off or removed it.`,
          notSwitchedOn: (connection, name) =>
            `${connection} was not used: ${name}'s owner switched it off for ${name}.`,
          token: (connection) =>
            `${connection} was not used: the service no longer accepts its access. An administrator can fix this in Settings > Connections.`,
          address: (connection) =>
            `${connection} was not used: its address is not allowed here.`,
          notConnection: (connection) =>
            `${connection} was not used: the service did not answer as a connection for AI tools.`,
          other: (connection, name) =>
            `${connection} did not give a result ${name} could use. Check the service before trying again.`,
        },
      },
      memory: {
        profileTitle: "Old profile",
        profileNote: (name) =>
          `${name} kept this profile before it became a synth and no longer uses it in any conversation.`,
        profileRemove: "Remove old profile",
        profileRemoveBody: (name) =>
          `This removes the old profile for good. What ${name} remembers otherwise stays.`,
        off: (name) =>
          `${name}'s memory is switched off. What it remembered is kept until you clear it.`,
      },
      company: {
        title: "Synth owners",
        total: (inUse, allowed) =>
          `${inUse} of the ${allowed} synths allowed here are in use.`,
        over: (inUse, allowed) =>
          `The company has ${inUse} synths and ${allowed} are allowed. No synth can be created until there are fewer than ${allowed}.`,
        providerOnly:
          "Only your provider can turn a person's account off or release their seat. Tell them when someone leaves.",
        perPerson: "Synths per person",
        person: "Person",
        owned: "Synths they own",
        perPersonNote:
          "These counts include private synths, which only their owners can see. You see shared synths by name below.",
        accountOff: "(account turned off)",
        accountOffNote:
          "Private synths of a person whose account is off come back with that person, or are deleted when your provider releases their seat. Your provider can also delete them, which frees their places without releasing the seat.",
        ownerless: "Synths without an owner",
        ownerlessNote:
          "These synths' owners have left. They keep working for the people they are shared with, but nothing about them can change until they have an owner. A synth shared with nobody can be used by nobody until then.",
        sharedWithNobody: "Shared with nobody",
        previous: (person) => `Previous owner: ${person}`,
        since: (date) => `No owner since ${date}`,
        reasonOff: "Account turned off",
        reasonLeft: "Seat released",
        none: "Every synth has an owner.",
        assign: "Assign owner",
        assignTitle: (count) =>
          count === 1
            ? "Assign an owner to 1 synth"
            : `Assign an owner to ${count} synths`,
        assignGets:
          "The person you choose becomes the owner at once, without being asked. They get each synth's brief, memory, library, assignments, settings, the people it is shared with and any files it kept from before the upgrade, but no conversation they are not in.",
        assignPreviousKeeps:
          "A previous owner whose account is turned off keeps access as a person the synth is shared with.",
        sharedTitle: "Shared synths",
        sharedNone: "There is no shared synth with an owner.",
        changeOwner: "Change owner",
        changeTitle: (count) =>
          count === 1
            ? "Change the owner of 1 synth"
            : `Change the owner of ${count} synths`,
        changeBody: (person) =>
          `${person} becomes the owner of the selected synths and can read their memory and library. The current owners keep access as people they are shared with. Everyone they are shared with sees who made the change.`,
        assigned: (name, person) => `${name}: ${person} is now its owner.`,
      },
      refusals: {
        unavailable: "This synth is not available to you.",
        "not-owner": (name, owner) =>
          `Only ${name}'s owner can do this. Ask ${owner}.`,
        ownerless: (name) =>
          `${name} has no owner, so this cannot be done. Ask an administrator to assign an owner to ${name}.`,
        "not-administrator": "Only administrators can do this.",
        "person-unavailable": (person) =>
          `${person} does not have an active account here, so nothing was changed for them.`,
        "no-access": {
          owner: (person, name) =>
            `${person} cannot be added: ${name} is not shared with them. Share ${name} with them first.`,
          participant: (person, name, owner) =>
            `${person} cannot be added: ${name} is not shared with them. Ask ${owner} to share ${name} with them first.`,
          participantOwnerless: (person, name) =>
            `${person} cannot be added: ${name} is not shared with them, and nobody can share ${name} until an administrator assigns an owner.`,
        },
        "is-owner": (person, name) =>
          `${person} owns ${name}, so they always have access.`,
        "synth-private":
          "A private synth cannot be shared or handed to another person.",
        "lifecycle-pending": {
          owner: (name) =>
            `A change to ${name} is not finished. Finish it or give it up on the Settings tab first.`,
          administrator: (name) =>
            `A change to ${name} is not finished, so its owner was not changed. Try again once the change is finished.`,
        },
        "synth-limit": {
          owner: (allowed) =>
            `The company has as many synths as are allowed (${allowed}). Delete one of yours that is no longer needed, or ask the owner of another synth to delete it.`,
          notOwner: (allowed) =>
            `The company has as many synths as are allowed (${allowed}). One must be deleted by its owner before a new one can be created.`,
          administrator: (provider) =>
            `You can also make yourself the owner of a shared synth or a synth without an owner on the Synth owners page and delete it, or ask ${provider} to allow more.`,
        },
        "synth-owner-limit": {
          self: (mine, perUser) =>
            `You own ${mine === 1 ? "1 synth" : `${mine} synths`}, and each person can own at most ${perUser}. To create one, first delete synths, or hand over shared ones, until you own fewer than ${perUser}.`,
          person: (person, perUser) =>
            `${person} already owns as many synths as one person can own here (${perUser}), so they cannot receive another.`,
        },
        "synth-none-free": (provider) =>
          `No synth can be created right now: the storage for a new synth is not ready. If a synth was deleted a moment ago, try again in a few minutes. Otherwise ask ${provider ?? "an administrator"}.`,
        "synth-paused": (name, owner) =>
          `${name} is paused. Nobody can send messages or change files until ${owner} resumes it.`,
        "synth-pausedOwnerless": (name) =>
          `${name} is paused and has no owner. Nobody can send messages or change files until an administrator assigns an owner who resumes it.`,
        "agent-not-active": (name, owner) =>
          `${name} is paused, so its assignments cannot start or change until ${owner} resumes it.`,
        "agent-not-activeOwnerless": (name) =>
          `${name} is paused and has no owner, so its assignments cannot start or change until an administrator assigns an owner who resumes it.`,
        "not-your-message":
          "Only the person who sent that message can change or repeat it.",
        "not-participant": "You are not in this conversation.",
        "already-participant": (person) =>
          `${person} is already in this conversation.`,
        "telegram-conversation":
          "Nobody can be added to a conversation held on Telegram.",
        "assignment-conversation":
          "This conversation belongs to an assignment. Nobody can be added to it or write in it.",
        "not-alone":
          "Someone else is in this conversation now, so it was not deleted. Press Remove from my list again to take it off your list only.",
        "not-in-folder": (file) =>
          `${file} is not in this conversation's files or in the library, so it cannot be shown or saved here.`,
        "files-full": {
          owner: (name) =>
            `${name}'s files are full, so nothing new can start. To make room, delete files on ${name}'s Files tab, or delete a conversation only you are in.`,
          participant: (name, owner) =>
            `${name}'s files are full, so nothing new can start. Delete files of a conversation you are in or a conversation only you are in, or ask ${owner} to remove files from the library.`,
          participantOwnerless: (name) =>
            `${name}'s files are full, so nothing new can start. Delete files of a conversation you are in or a conversation only you are in.`,
        },
        "source-not-shared": (name, file) =>
          `Only files in ${name}'s library, in its assignments or in Company shared can be given to an assignment. Save ${file} to the library first, then choose it from there.`,
        "same-owner": (person, name) =>
          `${person} already owns ${name}, so nothing was changed.`,
        "not-yours":
          "You can delete only the library files you saved yourself.",
        "not-between-agents":
          "A file cannot be copied directly from one synth's conversation to another synth's. Save it to My files first.",
        "not-available":
          "Connections for synths are switched off for this installation.",
      },
    },
    storageSpaces: {
      membersHint: "A synth's files are on the Files tab of that synth's page.",
      openSynths: "Open Synths",
      createOff: "New Spaces cannot be created here.",
      confirmAction: "Confirm action",
      recovery: "Backups and recovery",
      recoveryNotice:
        "These actions retire attached environments. Backups and restore staging use this space’s capacity.",
      backup: "Create backup",
      archive: "Archive space",
      deleteSpace: "Delete space",
      restore: "Restore files",
      consistentBackup: "Files captured after writers stopped",
      attachedEnvironments: "Attached environments",
      retireEnvironments: "Retire these environments",
      providerUnavailable:
        "The storage provider must reconnect before access can be retired.",
      pendingOperation: "Unconfirmed operation",
      acceptCurrentState: "Accept current file state",
      restoreNotice:
        "This replaces the current files with the selected backup. Current memberships stay in effect.",
      deleteNotice:
        "This removes the visible files and permanently closes the space. Retained backups remain under the retention policy.",
      acceptStateNotice:
        "The previous operation has an uncertain outcome. Accepting keeps the files exactly as they are and clears the pending state; it does not replay or claim completion of the previous operation. Inspect the files and recovery evidence first.",
      confirmLifecycle: "I have reviewed the effect of this action",
      recoveryPending:
        "File access is paused until the owner resolves pending recovery.",
      title: "Spaces",
      description:
        "Files and folders that belong to a space, independently of any conversation.",
      unavailable: "Spaces are unavailable",
      unavailableHint:
        "This deployment has not enabled a supported storage backend.",
      newSpace: "New space",
      spaceName: "Space name",
      custody: "Custody",
      personal: "Personal",
      company: "Company",
      noSpaces: "No spaces available",
      openRoot: "Root folder",
      path: "Folder path",
      newFolder: "New folder",
      newFile: "New text file",
      upload: "Upload file",
      loadError: "Unable to load this space. Reload to check current access.",
      operationError:
        "The operation did not complete. Your edit is kept here; check the message and current access before retrying.",
      truncated:
        "This folder listing reached its limit. Additional entries may exist.",
      readOnly: "Read only",
      editorNotice:
        "Saving uses the version you opened. If the file or your access changed, save fails and your draft stays here.",
      confirmRemove: "Remove this entry?",
      removeHint:
        "Files and empty folders are removed permanently. Nonempty folders must be emptied first.",
      newName: "Name or relative path",
      textContent: "File contents",
      quota: "Space capacity",
      copy: "Copy from another space",
      copySource: "Source space",
      sourcePath: "Source file path",
      destinationPath: "Destination file path",
      disclosure:
        "Copying can make existing private data available to the destination’s members.",
      disclosureLabel: "I authorize disclosure to the destination’s members",
      limitText:
        "Uploads and imports support files up to 64 MiB. The text editor supports UTF-8 files up to 1 MiB.",
      unsupportedEntry: "This entry cannot be accessed through the browser.",
      accessLabel: "Available actions",
      utf8Notice:
        "Text is displayed safely; active files are downloaded when opened.",
      back: "Parent folder",
      empty: "This folder is empty.",
      reload: "Reload",
      noEditor: "Binary and unsupported text files can be downloaded.",
    },
    extensions: {
      fileDestinationsUnavailable:
        "File destinations could not be checked. Reload to try again.",
      navigation: "Extensions",
      pageLoading: "Loading extension…",
      pageUnavailable: "Extension page unavailable",
      pageUnavailableHint:
        "This page is not registered, or its plugin is disabled or unavailable.",
      reload: "Reload",
      viewFailed: "Plugin view unavailable. Reload to retry.",
      actionFailed: "Extension action unavailable. Try again.",
    },
    // Locale meta
    locale: {
      localName: "English",
    },

    // Common
    common: {
      scrollToBottom: "Scroll to bottom",
      home: "Home",
      settings: "Settings",
      delete: "Delete",
      edit: "Edit",
      rename: "Rename",
      renameFailed: "Failed to rename thread.",
      share: "Share",
      openInNewWindow: "Open in new window",
      close: "Close",
      dialogContents: "Text of this dialog",
      conversation: "Conversation",
      dismiss: "Dismiss",
      more: "More",
      search: "Search",
      loadMore: "Load more",
      download: "Download",
      thinking: "Thinking",
      artifacts: "Artifacts",
      public: "Public",
      custom: "Custom",
      notAvailableInDemoMode: "Not available in demo mode",
      loading: "Loading...",
      version: "Version",
      lastUpdated: "Last updated",
      code: "Code",
      preview: "Preview",
      cancel: "Cancel",
      save: "Save",
      install: "Install",
      create: "Create",
      import: "Import",
      export: "Export",
      exportAsMarkdown: "Export as Markdown",
      exportAsJSON: "Export as JSON",
      exportSuccess: "Conversation exported",
      exportFailed: "Failed to export conversation.",
      editAndRerun: "Edit and rerun",
      updateAndRerun: "Update and rerun",
      editRerunWarning:
        "Rerunning restores conversation state only. Files, memory, and external actions are not undone.",
      branch: "Branch conversation",
      showArtifacts: "Show artifacts of this conversation",
      browser: "Browser",
      showBrowser: "Open browser panel",
    },

    runProgress: {
      residentPreparing: (name) => `Getting ${name} ready…`,
      residentStarting: (name) => `Starting ${name}'s workspace…`,
      residentStartingLong: (name) =>
        `Still starting ${name}'s workspace. After a quiet period this can take up to two minutes.`,
      residentStartFailed: (name, support) =>
        `${name}'s workspace did not start. Send your message again; if this keeps happening, ask ${support}.`,
      preparing: "Preparing your workspace…",
      workspaceStarting: "Starting a fresh workspace…",
      thinking: "Thinking…",
    },

    runDuration: {
      reasoning: "Reasoning",
      working: "Working…",
      completedIn: (duration) => `Completed in ${duration}`,
      description:
        "Total task time, including model reasoning, tool calls, and waiting.",
      lessThanSecond: "<1s",
      hours: (value) => `${value}h`,
      minutes: (value) => `${value}m`,
      seconds: (value) => `${value}s`,
      separator: " ",
    },

    // Home
    home: {
      docs: "Docs",
      blog: "Blog",
    },

    // Welcome
    welcome: {
      description: `Welcome to ${product}. With built-in and custom skills, ${product} helps you search on the web, analyze data, and generate artifacts like slides, web pages and do almost anything.`,

      createYourOwnSkill: "Create Your Own Skill",
      createYourOwnSkillDescription: `Create your own skill to release the power of ${product}. With customized skills,\n${product} can help you search on the web, analyze data, and generate\n artifacts like slides, web pages and do almost anything.`,
    },

    // Clipboard
    clipboard: {
      copyToClipboard: "Copy to clipboard",
      copiedToClipboard: "Copied to clipboard",
      failedToCopyToClipboard: "Failed to copy to clipboard",
      linkCopied: "Link copied to clipboard",
    },

    artifactSelection: {
      rewrite: "Rewrite selection",
      instructions:
        "Describe the change, then choose Rewrite selection. To ask a regular question, use Send.",
      exactRequired: "Switch to source to select an exact range for rewriting.",
      review: "Review replacement",
      original: "Selected passage",
      replacement: "Replacement",
      apply: "Apply to draft",
      applied: "Selection replaced in the draft. Review and save the artifact.",
      changed: "The file or draft changed. Select the passage again.",
      limit: "Select up to 12,000 characters.",
    },
    artifactEditing: {
      unsaved: "Unsaved",
      saving: "Saving...",
      saved: "Artifact saved",
      exit: "Exit editing",
      discard: "Discard changes",
      discardChanges: "Discard the unsaved changes to this artifact?",
      conflict:
        "This artifact changed after you started editing. Discard your draft and reload before saving.",
      conflictShort: "Changed remotely",
      runInProgress: "Wait for the current agent run to finish before saving.",
      saveFailed: "Failed to save artifact",
    },

    returnedFile: {
      preview: "File preview",
      back: "Back to the conversation",
      contents: "Contents of the file",
      more: "More for this file",
      selectFile: "Select a file",
      shared: "Shared with everyone at the company.",
      sharedDetail:
        "They can open a copy of the file as it was when you shared it.",
      shareDetail: "Everyone at the company can open a copy. You can undo it.",
      shareDetailWithoutUndo: "Everyone at the company can open a copy.",
      stopSharing: "Stop sharing with everyone",
      copyText: "Copy the text",
      saved: "Saved",
      savedNotice: "Saved to My files.",
      fileKind: (kind: string) => `${kind} file`,
      document: "Text document",
      spreadsheet: (kind: string) => `${kind} spreadsheet`,
      slides: "Presentation",
      unshowableSpreadsheet: "This spreadsheet cannot be shown here.",
      downloadSpreadsheet:
        "Download it to open it in your spreadsheet program.",
      unshowableDocument: "This document cannot be shown here.",
      downloadDocument: "Download it to open it in your document program.",
      unshowableSlides: "This presentation cannot be shown here.",
      downloadSlides: "Download it to open it in your presentation program.",
      unshowableFile: "This file cannot be shown here.",
      downloadFile: "Download it to open it in a compatible program.",
    },
    artifactPreview: {
      limited: (previewSize, totalSize) =>
        totalSize
          ? `Showing the first ${previewSize} of ${totalSize}.`
          : `Showing the first ${previewSize}.`,
      loadFullFile: "Load full file",
      loadingFullFile: "Loading full file...",
      retry: "Retry",
      busy: "Previews are busy. Try again in a moment.",
      previewFailed:
        "This file could not be previewed. You can still download it.",
      viewSource: "View source",
      missingTarget: "This link does not say which artifact to display.",
    },

    report: {
      draftKind: (number, kinds) =>
        kinds
          ? `Report · Draft ${number} · ${kinds}`
          : `Report · Draft ${number}`,
      openDraftReport: (title, number, kinds) =>
        `Open ${title}, report, draft ${number}${kinds ? `, ${kinds}` : ""}`,
      earlierDrafts: "Earlier drafts",
      draft: (number) => `Draft ${number}`,
      earlierDraft: (number) => `Draft ${number}, an earlier draft`,
      earlierCopy: (number) => `Draft ${number}, an earlier copy`,
      draftFurtherDown: (number) => `Draft ${number} is further down.`,
      copyFurtherDown: "Made again further down.",
      openEarlierDraft: (number, title) =>
        `Open draft ${number} of ${title}, an earlier draft`,
      openEarlierCopy: (number, title) =>
        `Open draft ${number} of ${title}, an earlier copy`,
      earlierDraftIntro: (number) => `This is draft ${number}.`,
      newestDraftSentence: (number) =>
        `Draft ${number} is the newest in this conversation.`,
      earlierDraftSheet: (number, newest) =>
        `This is draft ${number}. Draft ${newest} is the newest.`,
      earlierCopyIntro:
        "This draft was made again further down in this conversation.",
      earlierCopyDetail: "The later copy may have more files.",
      earlierCopySheet:
        "This draft was made again further down. The later copy may have more files.",
      openNewestDraft: (number) => `Open draft ${number}`,
      openLaterCopy: "Open the later copy",
      earlierShared: (number) =>
        `Draft ${number} is shared with everyone. This draft is not.`,
      earlierSharedIntro: (number) =>
        `Draft ${number} is shared with everyone at the company. This draft is not.`,
      earlierSharedDetail:
        "People who open the shared files see the earlier figures.",
      shareThisDraft: "Share this draft…",
      stopSharingDraft: (number) => `Stop sharing draft ${number}`,
      withheld: "No report was made.",
      withheldKind: "Report · not made",
      checkWithheld: "See what was checked",
      fileActions: "Report files",
      tryAgain: "Try again",
      kind: "Report",
      shortWord: "Word",
      shortExcel: "Excel",
      kindSeparator: ", ",
      kindLine: (kinds) => (kinds ? `Report · ${kinds}` : "Report"),
      fromReply: "Report from this reply",
      open: (title, kinds) =>
        `Open ${title}, report${kinds ? `, ${kinds}` : ""}`,
      pane: (title) => `Report: ${title}`,
      chooseDownload: (title) => `Download ${title}. Choose a file`,
      loading: "Getting the report…",
      unreadable:
        "This report cannot be shown on screen. Its files can still be opened and downloaded.",
      savedKinds: (kinds) => `In My files: ${kinds}`,
      sharedKinds: (kinds) => `Shared with everyone: ${kinds}`,
      sections: "Go to a section",
      top: "Top of the report",
      shareChoose: "Share with everyone…",
      shareHint:
        "Everyone at the company can open copies. You choose which files.",
      stopSharing: "Stop sharing with everyone",
      sharedDetail: (kinds) => `Shared: ${kinds}`,
      archive: (count) => `All ${count} files`,
      archiveHint: "In one compressed file (.zip)",
      downloading: (file) => `Downloading ${file}`,
      downloadingAll: (count) => `Downloading all ${count} files`,
      downloadFailed: (file) => `${file} could not be downloaded. Try again.`,
      checking: "Checking the files…",
      notChecked: "Not checked yet",
      uncertain: "Some files could not be checked. They may still be there.",
      checkAgain: "Check again",
      noFiles:
        "The files of this report are no longer available. Ask for the report again to get new ones.",
      wordKind: "Word document",
      excelKind: "Excel spreadsheet",
      saveHint: (folder) =>
        `They are saved in My files${folder ? `, in the folder ${folder}` : ""}. Files you attached and working files are not saved with them.`,
      saveCount: (count) =>
        count === 0
          ? "Save"
          : count === 1
            ? "Save 1 file"
            : `Save ${count} files`,
      shareCount: (count) =>
        count === 0
          ? "Share"
          : count === 1
            ? "Share 1 file"
            : `Share ${count} files`,
      tickOne: "Tick at least one file.",
      alreadySaved: "Already in My files",
      saving: "Saving…",
      sharing: "Sharing…",
      saved: (files, folder) =>
        `Saved to My files${folder ? `, in ${folder}` : ""}: ${files}.`,
      partiallySaved: (saved, total, files) =>
        `Saved ${saved} of ${total}. ${files} could not be saved.`,
      shareConfirmation:
        "Everyone at the company can open copies of the files you tick, as they are now. You can undo it.",
      shareFolder: (folder) =>
        `They go in Company shared${folder ? `, in the folder ${folder}` : ""}.`,
      sharedNotice: (files) =>
        `Shared with everyone at the company: ${files}. They can open copies of the files as they were when you shared them.`,
      workingFiles: (count) =>
        count === 1 ? "1 working file" : `${count} working files`,
      workingHint:
        "Made along the way. You do not need them to use the report.",
      dataFile: "Data file",
    },
    artifactViews: {
      noticeTone: {
        neutral: "Note:",
        positive: "OK:",
        warning: "Check this:",
        negative: "Problem:",
      },
      unsupported:
        "This file is not a supported result view. The original file remains available.",
      imageUnavailable: "This picture cannot be shown.",
      table: "Result table",
      exports: "Files",
      exportsHint:
        "Only selected files are saved or shared. Source files and images are not included automatically.",
      checkingFiles: "Checking file availability...",
      filesUncertain:
        "Some files could not be checked. Retry to check them again.",
      noAvailableFiles: "No presented download is currently available.",
      retry: "Retry check",
      collection: (name) => `Save and share destination: ${name}`,
      ignoredCollection:
        "The suggested folder is unavailable. Files will use the default destination.",
    },

    artifactArchive: {
      downloadCurrent: (count) =>
        `Download current versions (${count} ${count === 1 ? "file" : "files"})`,
      currentVersionNotice:
        "The file list comes from this response. Contents are the current versions and may have changed.",
      downloadFailed: "Failed to download artifact archive.",
    },

    // Citations
    citations: {
      sourcesSummary: (count) =>
        `Used ${count} ${count === 1 ? "source" : "sources"}`,
      citeCount: (count) => `${count} ${count === 1 ? "cite" : "cites"}`,
      copyReference: (title) => `Copy ${title} reference`,
      copiedReference: (title) => `Copied ${title} reference`,
    },

    // Workspace Changes
    workspaceChanges: {
      title: "Workspace changes",
      editedTitle: (count) =>
        `Edited ${count} ${count === 1 ? "file" : "files"}`,
      badge: (count, additions, deletions) =>
        `${count} ${count === 1 ? "file" : "files"} changed +${additions} -${deletions}`,
      viewChanges: "View changes",
      created: "Created",
      modified: "Modified",
      deleted: "Deleted",
      openFile: "Open file",
      loading: "Loading workspace changes...",
      noChanges: "No workspace changes recorded.",
      diffUnavailable: "Diff unavailable",
      binaryUnavailable: "Binary file. Diff unavailable.",
      largeUnavailable: "Large file. Diff omitted.",
      sensitiveUnavailable: "Sensitive path. Content hidden.",
      truncatedUnavailable: "Diff omitted because the change set is too large.",
      symlinkUnavailable: "Symlink change. Diff unavailable.",
      truncatedSummary: "Some changes were truncated.",
    },

    artifactDelivery: {
      verificationTitle: "File delivery could not be verified",
      verificationDescription:
        "The output check did not finish. Review the files before relying on this reply's completion claim.",
      title: (count) =>
        count === 1
          ? "1 file wasn't attached to the reply above"
          : `${count} files weren't attached to the reply above`,
      description: (count) =>
        count === 1
          ? "Open or download it here. The reply above may read as if it was already included."
          : "Open or download them here. The reply above may read as if they were already included.",
      shownOfTotal: (shown, total) => `Showing the first ${shown} of ${total}.`,
      receiptToast:
        "Your files were created, but we couldn't confirm they were saved to this chat. Reload to check.",
    },

    // Input Box
    inputBox: {
      conversationReference: {
        label: (title) => `Conversation: ${title}`,
        remove: (title) => `Remove conversation reference: ${title}`,
        imported: (filename, title, size) =>
          `Imported ${filename} from ${title} (${size})`,
        untitled: "Untitled conversation",
      },
      conversationFile: {
        menu: "From a conversation",
        device: "Upload from device",
        sources: "Choose a conversation",
        browseAgents: "Browse your conversations with synths",
        backToAgents: "Back to synths",
        noAgents: "You have no conversations with synths on this page.",
        noSources: "No other conversations on this page.",
        noFiles: "No files were presented on this page.",
        unavailable: "This file is no longer available.",
        loadFailed: "Could not load this list.",
        retry: "Try again",
        previous: "Back to conversations",
        give: "Give the file",
        copying: "Copying the file…",
        failed: "The file could not be attached.",
        unconfirmedOwn:
          "The copy could not be confirmed. Check this conversation’s uploads before selecting the file again.",
        uncertain: "The copy has not been confirmed.",
        check: "Check copy status",
        refused: "Access changed or the file is unavailable.",
        tooLarge: "The file exceeds the attachment limit.",
        from: (title) => `From ${title}`,
        giveTitle: (name) => `Give this file to ${name}?`,
        disclosure: (file, people) =>
          `${file} will be copied into this conversation. Everyone in it can open the copy: ${people}. Your own copy stays where it is.`,
        disclosureAlone: (file) =>
          `${file} will be copied into this conversation. Your own copy stays where it is.`,
        changed: (time) => `Changed ${time}`,
      },
      agentFile: {
        attach: (name) => `Attach a file for ${name}`,
        hint: (name) =>
          `Only the people in this conversation can open the files you attach here. ${name} itself can read all its files, and could pass on what is in them if someone asks it to.`,
        sendWaits: "Wait until the files are saved.",
        uploading: (percent) => `Uploading… ${percent}%`,
        saved: "Saved in this conversation",
        savedAs: (file) => `Saved as ${file}`,
        refused: (file) => `${file} could not be saved. Try again.`,
        noAccess: (name) => `You can no longer give files to ${name}.`,
        tooLarge: (file, max) =>
          `${file} is larger than ${max}, the most one file can be.`,
      },
      placeholder: "How can I assist you today?",
      createSkillPrompt:
        "We're going to build a new skill step by step with `skill-creator`. To start, what do you want this skill to do?",
      addAttachments: "Add attachments",
      inputPolish: "Polish input",
      inputPolishing: "Polishing input...",
      inputPolishNoChanges: "This input is already clear.",
      inputPolishFailed: "Failed to polish input.",
      inputPolishUndo: "Undo polish",
      inputPolishCancel: "Cancel polishing",
      voiceRecordingStart:
        "Record audio and send it to the configured transcription service.",
      voiceRecordingUnsupported:
        "Recording requires HTTPS (or localhost) and a browser that supports microphone recording.",
      voiceRecordingListening:
        "Recording… Finish to review or polish your text.",
      voiceInputStarting: "Waiting for microphone…",
      voiceInputFinishing: "Transcribing audio…",
      voiceInputCancel: "Cancel voice input",
      voiceInputTooLarge:
        "Recording exceeds the size limit. Please try a shorter recording.",
      voiceInputUnavailable:
        "Voice input is no longer enabled. Your draft has been kept.",
      voiceInputStartLabel: "Dictate with voice",
      voiceInputStopLabel: "Stop voice input",
      voiceInputStart: `Dictate with voice. ${product} receives only transcribed text; audio is handled by your browser or system speech service.`,
      voiceInputStop: "Stop voice input",
      voiceInputListening: "Listening... Click to stop voice input.",
      voiceInputUnsupported:
        "Voice input is not supported in this browser. Try Chrome or Edge.",
      voiceInputPermissionDenied:
        "Microphone access was denied. Allow microphone access and try again.",
      voiceInputMicrophoneUnavailable:
        "No microphone was detected. Check your device input and try again.",
      voiceInputUnsupportedLanguage:
        "Voice input does not support the current language in this browser.",
      voiceInputNetworkError:
        "Voice input could not reach the browser speech service.",
      voiceInputNoSpeech: "No speech was detected. Please try again.",
      voiceInputFailed: "Voice input failed. Please try again.",
      mode: "Mode",
      flashMode: "Flash",
      flashModeDescription: "Fast and efficient, but may not be accurate",
      reasoningMode: "Reasoning",
      reasoningModeDescription:
        "Reasoning before action, balance between time and accuracy",
      proMode: "Pro",
      proModeDescription:
        "Reasoning before executing, get more accurate results, may take more time",
      ultraMode: "Ultra",
      ultraModeDescription:
        "Pro mode with a visible plan and subagents to divide work; best for complex multi-step tasks",
      reasoningEffort: "Reasoning Effort",
      reasoningEffortMinimal: "Minimal",
      reasoningEffortMinimalDescription: "Retrieval + Direct Output",
      reasoningEffortLow: "Low",
      reasoningEffortLowDescription: "Simple Logic Check + Shallow Deduction",
      reasoningEffortMedium: "Medium",
      reasoningEffortMediumDescription:
        "Multi-layer Logic Analysis + Basic Verification",
      reasoningEffortHigh: "High",
      reasoningEffortHighDescription:
        "Full-dimensional Logic Deduction + Multi-path Verification + Backward Check",
      modelsLoading: "Loading models…",
      modelsUnavailable:
        "No models are available. Add a provider key in Account settings or contact an administrator.",
      modelsLoadFailed: "Models could not be loaded. Retry to send your draft.",
      modelsRetry: "Reload models",
      searchModels: "Search models...",
      followupLoading: "Generating follow-up questions...",
      followupConfirmTitle: "Send suggestion?",
      followupConfirmDescription:
        "You already have text in the input. Choose how to send it.",
      followupConfirmAppend: "Append & send",
      followupConfirmReplace: "Replace & send",
      suggestionPlaceholderRequired:
        "Replace the suggestion placeholder before sending.",
      goalCommandDescription: "Set, show, or clear an active goal",
      compactCommandDescription:
        "Compact earlier context while keeping the full chat visible",
      goalLabel: "Goal",
      goalContinuing: "Continuing {count}/{max}",
      goalContinuationTooltip:
        "Auto-continued {count}/{max} times toward the goal; stops at the limit.",
      goalSet: "Goal set.",
      goalCleared: "Goal cleared.",
      goalNone: "No active goal.",
      goalActive: "Active goal: {goal}",
      goalFailed: "Goal command failed.",
      goalTooLong: "Goal is too long. Keep it under {max} characters.",
      goalLengthCounter: "Goal length: {length}/{max} characters",
      compactSuccess:
        "Earlier context compacted. The full chat remains visible; future model calls will use the summary and recent messages.",
      compactSkipped: "The current context does not need compaction yet.",
      compactFailed: "Context compaction failed.",
      pleaseWaitStreaming: "Please wait for the current response to finish.",
      runInputMode: "Send while working",
      queueMode: "Queue",
      steerMode: "Steer",
      queueModeHelp: "Send a message or files after the current task finishes",
      steerModeHelp: "Adjust the current task with text only",
      runInputSend: "Send update",
      runInputSteerTextOnly:
        "Steer accepts text only. Use Queue to send files.",
      runInputUnsupported:
        "Send linked files, quotes, and slash commands after the current task finishes.",
      runInputFilesNotReady:
        "The selected files are unavailable. Your draft was kept.",
      runInputFilesQueued: "Message with attachments queued.",
      runInputFilesTooLarge:
        "The queued files exceed the upload limit. Your draft was kept.",
      runInputFilesFull:
        "There is not enough space to queue these files. Your draft was kept.",
      runInputUnavailable:
        "The message was not confirmed. Check the task status and try again; your draft is kept.",
      send: "Send",
      stopRun: "Stop current task",
      runInputQueued: "Queued",
      runInputSteering: "Waiting to apply",
      runInputUnapplied: "Not applied in this run",
      runInputFilesUnapplied: "Delivery failed",
      runInputRetry: "Send again",
      runInputCancel: "Remove this message",
      runInputDispatching: "Pending confirmation",
    },

    chat: {
      conversationLoadFailed: "This conversation could not be loaded.",
      earlierMessagesFailed: "Earlier messages could not be loaded.",
      retryEarlierMessages: "Try again",
      reloadConversation: "Reload conversation",
      filesFull: (support) =>
        `Your files are full, so a new conversation cannot start. Delete files in My files or delete old conversations, then start the conversation again. If that is not enough, ask ${support} for more room.`,
      filesPreparing: (support) =>
        `Your files are being prepared. Chats run without them for now. If this lasts longer than an hour, ask ${support}.`,
      filesNoSeat: (administrator, provider) =>
        administrator
          ? `Files are not available for your account: more accounts exist here than seats. Ask ${provider} for more seats.`
          : "Files are not available for your account, so chats run without them. Ask an administrator.",
      filesFault: (support) =>
        `Files are not available because of a storage fault, so chats run without them for now. Ask ${support} to fix it.`,
      filesUnavailable:
        "Files are not available right now. Chats work without files until this is fixed.",
      myFilesUnchecked:
        "Your files did not pass the safety check, so chats run without them. Everything in them is kept.",
    },
    auth: {
      noSeats:
        "No seat is free for a new account here. Ask your administrator.",
    },

    // Sidebar
    sidebar: {
      menu: "Menu",
      openMenu: "Open the menu",
      hideMenu: "Hide the menu",
      closeMenu: "Close the menu",
      recentEmpty: "No chats yet. Your conversations will be listed here.",
      recentLoading: "Loading…",
      recentFailed: "Your chats could not be loaded.",
      recentRetry: "Try again",
      synths: "Synths",
      synthsMark: (count) => `${count} new`,
      synthsMarkOwnerless: (count, ownerless) =>
        `${count} new, ${ownerless} without an owner`,
      synthsOff: "Synths are not offered here.",
      synthsUnavailable: "Synths are not available right now.",
      newChat: "New chat",
      chats: "Chats",
      channels: "Channels",
      recentChats: "Recent chats",
      synthChat: (title, synth) => `${title}, with ${synth}`,
      colleagueSynthChat: (title, synth, person) =>
        `${title}, with ${synth}, ${person}'s conversation`,
      demoChats: "Demo chats",
      scheduledTasks: "Scheduled tasks",
      files: "Files",
    },

    files: {
      saveFull: (support) =>
        `Your files are full, so the file could not be saved to My files. Delete files in My files or delete old conversations, then try again. If that is not enough, ask ${support} for more room.`,
      busy: "Your files are being changed right now. Try again in a moment.",
      title: "My files",
      filterLabel: "Find loaded files",
      filterPlaceholder: "Name or folder",
      clearFilter: "Clear filter",
      sortLabel: "Sort files",
      sortName: "Name",
      sortNewest: "Newest",
      foundCount: (found, loaded) =>
        `Showing ${found.toLocaleString()} of ${loaded.toLocaleString()} loaded files`,
      noMatches: "No loaded files match",
      noMatchesHint: "Try another name or folder, or clear the filter.",
      description:
        "What you kept, from every conversation. You can use these in any chat.",
      empty: "Nothing kept yet",
      emptyHint:
        "Save a report or an upload from a conversation and it will be here next time.",
      loadFailed: "Couldn't load your files",
      retry: "Try again",
      name: "Name",
      folder: "Folder",
      size: "Size",
      modified: "Modified",
      actions: "Actions",
      download: "Download",
      delete: "Delete",
      deleteTitle: "Delete file?",
      deleteConfirm: (name) => `Delete ${name}? This cannot be undone.`,
      deleting: "Deleting…",
      deleted: (name) => `Deleted ${name}`,
      deleteFailed: "Couldn't delete the file. Try again.",
      truncated: (count) =>
        `Showing the first ${count.toLocaleString()} files.`,
      saveToMyFiles: "Save to My files",
      saving: "Saving…",
      saved: (name) => `Saved ${name} to My files`,
      savedToFolder: (name, folder) =>
        `Saved ${name} to My files, in ${folder}`,
      savedMany: (count) => `Saved ${count} files to My files`,
      savedManyToFolder: (count, folder) =>
        `Saved ${count} files to My files, in ${folder}`,
      savedSome: (kept, total) =>
        `Saved ${kept} of ${total}. Couldn't save the rest. Try again.`,
      saveFailed: "Couldn't save to My files. Try again.",
      openMyFiles: "Open My files",
      pageTitle: "Files",
    },

    shared: {
      full: (support) =>
        `Company shared is full, so the file could not be shared. Remove what you shared and no longer need, or ask ${support} for more room.`,
      busy: "Company shared is being changed right now. Try again in a moment.",
      unchecked:
        "Company shared did not pass the safety check and cannot be opened. Everything in it is kept.",
      title: "Company shared",
      description:
        "What anyone at the company published. Everyone here can open these, in any chat.",
      empty: "Nothing shared yet",
      emptyHint:
        "Use Share with everyone — on a report in a conversation, or on one of your files — and it will show up here for everyone at the company.",
      loadFailed: "Couldn't load what was shared",
      publishedBy: (who) => `Shared by ${who}`,
      publishedByNobody: "No record of who shared this",
      publisher: "Shared by",
      published: "Shared on",
      remove: "Remove",
      removeTitle: "Remove from Company shared?",
      removeConfirm: (name) =>
        `Remove ${name} from Company shared? Nobody at the company will be able to open it here. Your own copy, if you have one, stays.`,
      removing: "Removing…",
      removed: (name) => `Removed ${name} from Company shared`,
      removeFailed: "Couldn't remove it. Try again.",
      truncated: (count) =>
        `Showing the first ${count.toLocaleString()} files.`,
      shareWithEveryone: "Share with everyone",
      sharing: "Sharing…",
      shared: (name) => `Shared ${name} with everyone at the company`,
      sharedInFolder: (name, folder) =>
        `Shared ${name} with everyone at the company, in ${folder}`,
      sharedMany: (count) =>
        `Shared ${count} files with everyone at the company`,
      sharedManyInFolder: (count, folder) =>
        `Shared ${count} files with everyone at the company, in ${folder}`,
      sharedSome: (published, total) =>
        `Shared ${published} of ${total}. Couldn't share the rest. Try again.`,
      shareFailed: "Couldn't share it. Try again.",
      openShared: "Open Company shared",
      undo: "Undo",
      undone: (name) => `Took ${name} back out of Company shared`,
      alreadyShared: (name) => `${name} is already shared with everyone`,
      alreadySharedAs: (name, sharedAs) =>
        `${name} is already shared with everyone, as ${sharedAs}`,
      alreadySharedMany: (count) =>
        `All ${count} files are already shared with everyone`,
    },

    backgroundTasks: {
      label: "Background tasks",
      title: "Background tasks",
      description: "Long-running work of connections in this chat.",
      active: "Active",
      recent: "Recent",
      empty: "No background tasks yet",
      emptyHint:
        "Long-running work started through a connection in this chat appears here.",
      loadFailed: "Couldn't load background tasks",
      retry: "Try again",
      cancel: "Cancel task",
      cancelling: "Cancelling…",
      cancelFailed: "Failed to cancel task",
      cancellationRetrying: (attempt) =>
        `Cancellation attempt ${attempt} failed; ${product} will keep retrying.`,
      notificationRetrying: (attempt) =>
        `Chat notification attempt ${attempt} failed; ${product} will retry with backoff.`,
      notificationStopped:
        "Chat notification delivery stopped after repeated or permanent failures.",
      trackingDegraded: `Status checks are delayed; ${product} is still retrying.`,
      viewDetails: "View details",
      hideDetails: "Hide details",
      detailsFailed: "Couldn't load task details",
      result: "Result",
      resultArtifact: "Result artifact",
      inputRequired: "Input required",
      inputUnavailable:
        "This integration cannot send your response back to the remote task yet.",
      lastPollError: "Latest status error",
      created: (time) => `Started ${time}`,
      updated: (time) => `Updated ${time}`,
      status: {
        submitted: "Submitted",
        working: "Working",
        inputRequired: "Input needed",
        completed: "Completed",
        failed: "Failed",
        cancelled: "Cancelled",
      },
    },

    subagentBatches: {
      jobState: {
        waiting: "Waiting to start.",
        working: "Working in this conversation.",
        done: "Final reply completed.",
        ended: "The follow-up ended.",
      },
      jobReasons: {
        "execution-unavailable": "The workspace is unavailable.",
        "start-failed": "The workspace could not start yet.",
        "starting-elsewhere": "The workspace is starting.",
        "run-limit": "The synth is working in other conversations.",
        "goal-active": "A goal is active in this conversation.",
        unavailable: "Large jobs were unavailable.",
        interrupted:
          "Work was interrupted. You can ask for a new reply using the saved results.",
        cancelled: "The job was stopped.",
        stopped_by_requester: "Stopped by you.",
        stopped_by_manager: "Stopped by the synth's owner.",
        source_ended: "The original request stopped.",
        start_timeout: "The job could not start within the allowed time.",
        time_limit: "The job reached its time limit.",
        "account-changed": "Your account changed.",
        "access-lost": "Access to this conversation changed.",
        "agent-paused": "The synth is paused.",
        "agent-archived": "The synth is unavailable.",
        "cannot-run": "The synth is unavailable.",
        "files-full": "The synth's file storage is full.",
        busy: "The conversation or workspace is busy.",
        restarting: "The workspace is restarting.",
        "waiting-for-answer": "A response is needed in this conversation.",
        "storage-busy": "The workspace storage is busy.",
      },
      finishedChecks: (finished, total) =>
        `${finished} of ${total} checks finished.`,
      conversationBusy: "This conversation is busy until the large job ends.",
      deadlineSummary: (count) =>
        `Time limit reached. ${count === 1 ? "1 check did" : `${count} checks did`} not finish in time.`,
      itemDeadline: "This check did not finish before the time limit.",
      unavailableNotice: (finished, total) =>
        `This large job was cancelled before it finished. Large jobs were unavailable. ${finished} of ${total} checks finished. You can read the results in Batches. Nothing more will run for this job.`,
      openPanel: "Open Batches",
      askAgain: "Ask again to start a new job.",
      switchedOff: "Large jobs are switched off here for now.",
      dismiss: "Dismiss",
      followUpPending:
        "The requested follow-up will continue after this batch.",
      followUpStopped: "Automatic follow-up has stopped.",
      label: "Batches",
      title: "Subagent batches",
      description: "Durable, restart-safe work for many independent items.",
      workerUnavailable:
        "The batch worker is not running. Historical batches remain available in read-only mode.",
      empty: "No subagent batches yet",
      emptyHint:
        "Explicit batch_task submissions in this chat will appear here.",
      loadFailed: "Couldn't load subagent batches",
      active: "Active",
      recent: "Recent",
      pause: "Pause",
      resume: "Resume",
      cancel: "Cancel",
      retryItem: "Retry",
      exportResults: "Export JSONL",
      viewItems: "View items",
      hideItems: "Hide items",
      itemsFailed: "Couldn't load batch items",
      progress: (completed, total) => `${completed} of ${total} finished`,
      limits: (live, running) => `Live ${live} · running ${running}`,
      status: {
        queued: "Queued",
        running: "Running",
        paused: "Paused",
        completed: "Completed",
        failed: "Failed",
        cancelled: "Cancelled",
      },
    },

    // Scheduled tasks
    scheduledTasks: {
      overview: scheduledTaskOverviewEnglish,
      quota: {
        count: (count, limit) => `${count} of ${limit} active scheduled tasks`,
        atLimit:
          "Pause or delete an active task, or wait for one to finish, before adding or resuming a task.",
        aboveLimit: (count, limit) =>
          `You have ${count} active scheduled tasks and the limit is ${limit}. They keep running. To add or resume one, pause or delete tasks until fewer than ${limit} are active.`,
      },
      refusals: {
        quota: (limit) =>
          `The limit is ${limit} active scheduled tasks. Pause or delete a task, or wait for one to finish, and try again.`,
        quotaWithoutLimit:
          "You have reached the active scheduled task limit. Pause or delete a task, or wait for one to finish, and try again.",
        messages: {
          once_in_past: "Choose a time in the future for this one-time task.",
          once_too_soon:
            "The time is too soon for this task to start. Choose a later time and try again.",
          once_time_passed:
            "The time for this one-time task has passed. Choose a new future time and try again.",
          invalid_request:
            "The task could not be saved, because something in it is not accepted. Check each field and try again.",
          invalid_schedule:
            "The schedule is not valid. Check the cron expression, or choose a preset under Repeat.",
          invalid_schedule_type:
            "This kind of schedule is not available here. Choose one under Repeat, or a one-time task.",
          invalid_timezone:
            "The timezone is not recognised. Check the Timezone field.",
          interval_too_short:
            "A task cannot repeat more often than every {minimumInterval}.",
          interval_too_long:
            "A task cannot repeat less often than every {maximumInterval}.",
          invalid_context_mode: "Choose Fresh thread or Reuse thread.",
          reuse_thread_requires_thread:
            "Reuse thread needs a conversation. Enter its Thread ID, or choose Fresh thread.",
          thread_not_found:
            "That conversation was not found, or it is not yours. Check the Thread ID, or choose Fresh thread.",
          invalid_assistant: "This task names an agent that cannot be used.",
          unknown_assistant:
            "The agent this task names does not exist. It may have been deleted.",
          invalid_goal:
            "The goal is not accepted. It can have at most {characterLimit} characters.",
          goal_requires_fresh_thread:
            "A task with a goal has to start a fresh thread each time. Choose Fresh thread.",
          invalid_stop_condition:
            "The stop condition is not accepted. It can have at most {characterLimit} characters.",
          invalid_notification_group:
            "That group cannot be notified. Choose a connected group of your own.",
          invalid_max_runs:
            "The maximum number of runs has to be a whole number above zero.",
          end_at_in_past: "The end time has to be in the future.",
          end_at_before_first_run:
            "The end time comes before the first run. Set a later end time.",
          frequent_requires_limit:
            "A task that runs more often than once an hour needs an end time or a maximum number of runs, and this page cannot set either. Give the schedule a fixed minute, so that it runs at most once an hour.",
          max_runs_not_above_used:
            "This task has already run {runsUsed} times. Set the maximum number of runs above {runsUsed}.",
          limits_exhausted:
            "This task has used all {maximumRuns} of its runs, and this page cannot raise that number. Use Duplicate to make a new task.",
          task_not_found:
            "This task no longer exists. It may have been deleted. Reload the page to see your tasks.",
          task_running:
            "This task is running now. Try again when the run has finished.",
          run_queued:
            "A run of this task is waiting to start. Try again when it has finished, or press Pause to cancel the waiting run.",
          task_changed:
            "This task was changed somewhere else in the meantime. Reload the page and make your change again.",
          task_finished:
            "This task has finished. Press Resume to put it back on its schedule.",
          scheduler_not_running:
            "A new task cannot be created now. Nothing is running schedules here, so it would never run. Ask an administrator.",
          scheduler_unavailable:
            "Scheduled tasks are not available right now. Try again in a few minutes.",
          trigger_failed: "The task could not be started. Try again.",
        },
        endTimeExhausted:
          "This task's end time has passed, and this page cannot change it. Use Duplicate to make a new task.",
        generic: "The scheduled task action could not be completed.",
      },
      notice: {
        failed: (title, day, time) =>
          `“${title}” did not finish ${day} at ${time}.`,
        failures: (title, count, day, time) =>
          `“${title}” did not finish ${count} times. The last was ${day} at ${time}.`,
        paused: (product, title, day) => `${product} paused “${title}” ${day}.`,
        failedTasks: (count) => `${count} scheduled tasks did not finish.`,
        pausedTasks: (count) => `${count} scheduled tasks were paused.`,
        mixedTasks: (count, failed, paused) =>
          `${count} scheduled tasks need a look: ${failed} did not finish, ${paused} ${paused === 1 ? "was" : "were"} paused.`,
        failedMark: (count) =>
          count === 1
            ? "Scheduled tasks: 1 task did not finish"
            : `Scheduled tasks: ${count} tasks did not finish`,
        pausedMark: (count) =>
          count === 1
            ? "Scheduled tasks: 1 task was paused"
            : `Scheduled tasks: ${count} tasks were paused`,
        mixedMark: (count) => `Scheduled tasks: ${count} tasks need a look`,
        timeInZone: (time, zone) =>
          `${time}, ${zone === "UTC" ? zone : `${zone} time`}`,
        open: "Open the task",
        openList: "Open Scheduled tasks",
        dismiss: "Dismiss",
        dismissFailed: "The task notice could not be cleared. Try again.",
      },
      outcome: {
        failing: "Failing",
        openConversation: "Open conversation",
        details: "Error details",
        unknownFailure:
          "The task could not finish. Review the details and try again.",
        noConversation: "No conversation was started for this run.",
        errors: {
          restarted:
            "The server restarted before the task finished. Try again.",
          lease_lost:
            "The server stopped responding while the task was running. Try again.",
          queue_timeout: "The task waited too long to start. Try again later.",
          paused_while_queued:
            "The task was paused before it started. Resume it when you are ready.",
          deleted_while_queued:
            "The task was deleted before it started. Create a new task if you still need it.",
          end_reached:
            "The task reached its scheduled end. Set a new schedule to run it again.",
          interrupted:
            "The task was stopped before it finished. Run it again if needed.",
          agent_stop:
            "The task reached its stopping condition. Review that condition before resuming.",
          consecutive_unmet:
            "The task missed its goal three times in a row. Review the goal before resuming.",
          schedule_invalid:
            "The next run time could not be calculated. Fix the schedule before resuming.",
          stopped_early:
            "The task stopped before it finished. Review the task and try again.",
          sandbox_capacity_exceeded:
            "No execution space was available for the task. Try again later.",
          loop_capped:
            "The task repeated the same action until it was stopped. Change the instructions before trying again.",
          token_capped:
            "The task ran out of its available text. Shorten the instructions before trying again.",
          safety_capped:
            "The model declined to continue. Review the instructions before trying again.",
          model_length_capped:
            "The answer exceeded its length limit. Ask for a shorter answer and try again.",
          subagent_limit_capped:
            "The task needed more helpers than it can use. Split it into smaller tasks and try again.",
          time_limit: "The task exceeded its time limit. Try a shorter task.",
        },
      },
      scheduleType: {
        cron: "Recurring",
        once: "One-time",
      },
      preset: {
        label: "Repeat",
        hourly: "Hourly",
        daily: "Daily",
        weekly: "Weekly",
        monthly: "Monthly",
        custom: "Custom cron",
      },
      fields: {
        minute: "Minute",
        time: "Time",
        weekday: "On",
        dayOfMonth: "Day of month",
        cron: "Cron expression",
        cronPlaceholder: "0 9 * * *",
        runAt: "Run at",
        timezone: "Timezone",
      },
      weekdays: {
        mon: "Mon",
        tue: "Tue",
        wed: "Wed",
        thu: "Thu",
        fri: "Fri",
        sat: "Sat",
        sun: "Sun",
      },
      preview: "Preview",
      cronHelp: "Open crontab.guru",
      create: {
        title: "Create scheduled task",
        taskTitle: "Task title",
        prompt: "Prompt",
        submit: "Create",
        fillRequired: "Fill all required fields",
      },
      context: {
        fresh: "Fresh thread",
        reuse: "Reuse thread",
        threadIdPlaceholder: "Thread ID",
        reuseNoticeTitle: "Uses this thread's conversation history",
        reuseNoticeDescription: `If this thread has an active run at the scheduled time, ${product} queues this occurrence and starts it when the thread is available. It fails if the configured queue wait limit is exceeded.`,
      },
      scheduler: {
        offTitle: "Scheduling is turned off",
        offDescription:
          "Your schedules are saved, but nothing is running them, so the times shown will not arrive on their own. You can still start one yourself with Trigger now. Ask an administrator to turn scheduling back on.",
        unavailableTitle: "Nothing is running these schedules",
        unavailableDescription:
          "Your schedules are saved, but this workspace has no scheduler, so the times shown will not arrive. Ask an administrator to add one.",
        stoppedTitle: "The scheduler has stopped",
        stoppedDescription:
          "Scheduling is turned on, but no scheduler is running here, so the times shown will not arrive on their own. You can still start one yourself with Trigger now. Ask an administrator to restart it.",
        overdue: "this time has passed",
      },
      actions: {
        edit: "Edit",
        cancelEdit: "Cancel edit",
        pause: "Pause",
        resume: "Resume",
        trigger: "Trigger now",
        duplicate: "Duplicate",
        duplicateTitleSuffix: " (Copy)",
        delete: "Delete",
      },
      deleteConfirm:
        "Are you sure you want to delete this scheduled task? This action cannot be undone.",
      errors: {
        create: "Failed to create scheduled task",
        update: "Failed to update scheduled task",
        pause: "Failed to pause scheduled task",
        resume: "Failed to resume scheduled task",
        trigger: "Failed to trigger scheduled task",
        delete: "Failed to delete scheduled task",
      },
      edit: {
        titlePlaceholder: "Edit title",
        promptPlaceholder: "Edit prompt",
        submit: "Save edit",
      },
    },

    // Agents
    agents: {
      title: "Custom agents",
      description:
        "Create and manage custom agents with specialized prompts and capabilities.",
      newAgent: "New Agent",
      emptyTitle: "No custom agents yet",
      emptyDescription:
        "Create your first custom agent with a specialized system prompt.",
      featureDisabledTitle: "Agents feature is not enabled",
      featureDisabledDescription:
        "This feature is not enabled on this server. Please contact your administrator.",
      chat: "Chat",
      delete: "Delete",
      deleteConfirm:
        "Are you sure you want to delete this agent? This action cannot be undone.",
      deleteSuccess: "Agent deleted",
      newChat: "New chat",
      createPageTitle: "Design your Agent",
      createPageSubtitle:
        "Describe the agent you want — I'll help you create it through conversation.",
      nameStepTitle: "Name your new Agent",
      nameStepHint:
        "Letters, digits, and hyphens only — stored lowercase (e.g. code-reviewer)",
      nameStepPlaceholder: "e.g. code-reviewer",
      nameStepContinue: "Continue",
      nameStepInvalidError:
        "Invalid name — use only letters, digits, and hyphens",
      nameStepAlreadyExistsError: "An agent with this name already exists",
      nameStepNetworkError:
        "Network request failed — check your network or backend connection",
      nameStepCheckError:
        "Could not verify name availability — please try again",
      nameStepCheckErrorWithDetail: "Name check failed: {detail}",
      nameStepApiDisabledError:
        "Custom agent management is not enabled on this server. Please contact your administrator.",
      nameStepBootstrapMessage:
        "The new custom agent name is {name}. Help me design its purpose, behavior, and SOUL.md before saving it.",
      save: "Save agent",
      saving: "Saving agent...",
      saveRequested: `Save requested. ${product} is generating and saving an initial version now.`,
      saveHint:
        "You can save this agent at any time from the top-right menu, even if this is only a first draft.",
      saveCommandMessage:
        "Please save this custom agent now based on everything we have discussed so far. Treat this as my explicit confirmation to save. If some details are still missing, make reasonable assumptions, generate a concise first SOUL.md in English, and call setup_agent immediately without asking me for more confirmation.",
      agentCreatedPendingRefresh: `The agent was created, but ${product} could not load it yet. Please refresh this page in a moment.`,
      more: "More actions",
      agentCreated: "Agent created!",
      startChatting: "Start chatting",
      backToGallery: "Back to Gallery",
      settings: "Model settings",
      settingsTitle: "Model settings",
      settingsDescription:
        "Choose the default model and generation parameters for this agent. Changes take effect on the next message.",
      settingsModel: "Default model",
      settingsModelDefault: "Use global default",
      settingsTemperature: "Temperature",
      settingsTemperatureHint:
        "0 = deterministic, higher = more creative (0–2).",
      settingsMaxTokens: "Max output tokens",
      settingsMaxTokensPlaceholder: "Inherit from model",
      settingsThinking: "Thinking mode",
      settingsThinkingOn: "On",
      settingsThinkingOff: "Off",
      settingsReasoningEffort: "Reasoning effort",
      settingsInherit: "Inherit",
      settingsSaved: "Model settings saved",
      settingsInvalidTemperature: "Temperature must be between 0 and 2",
      settingsInvalidMaxTokens:
        "Max output tokens must be a positive integer up to 200,000",
    },

    // Breadcrumb
    breadcrumb: {
      workspace: "Workspace",
      chats: "Chats",
    },

    blocking: {
      notFoundDetail:
        "The conversation or file may have been deleted, or the address may be mistyped.",
      supportLine: (provider) => `Service and support: ${provider}`,
      supportName: (provider) => `${provider} support`,
      loadingWorkspace: "Loading workspace",
      notFoundTitle: "Page not found",
      notFoundMessage: "This address does not open a page.",
      goToStart: "Go to the start",
      errorTitle: "Page unavailable",
      errorMessage: "This page could not load.",
      retry: "Try again",
    },

    // Workspace
    workspace: {
      settingsSignedIn: (person) => `Signed in as ${person}. Settings and more`,
      signedInAs: (address) => `Signed in as ${address}`,
      skipToMessage: "Skip to the message box",
      skipToContent: "Skip to the content",
      offlineHeading: `${product} cannot reach its server.`,
      offlineUnknownHeading: "The server cannot be reached.",
      offlineBody:
        "This page cannot open until the server answers. It tries again by itself every few seconds.",
      offlineLastTried: (time, seconds) =>
        `Last tried at ${time}. Trying again in ${seconds} seconds.`,
      offlineTryNow: "Try now",
      providerSupport: (providerName) => `Contact ${providerName} support`,
      settingsAndMore: "Settings and more",
      about: `About ${product}`,
      logout: "Sign out",
      gatewayUnavailable: "Gateway is temporarily unavailable.",
      gatewayUnavailableRetrying: "Retrying in the background…",
      connectionUnreachable: `${product} cannot reach its server. What you do now may not be saved or sent. Trying again…`,
      connectionRestored: "Connected again.",
      modelLoadFailed:
        "Models couldn't be loaded. Model selection and token usage may be unavailable.",
      modelLoadRetry: "Retry",
      modelLoadRetrying: "Retrying…",
    },

    // Download all my data
    accountExport: {
      menuItem: "Download all my data",
      title: "Download all my data",
      description: `A copy of what you have in ${product}: your conversations and their files, My files, what ${product} remembers about you, your scheduled tasks and your settings. A list of everything in it is inside the download.`,
      onlyYours:
        "Only your own work: nothing from anyone else, and none of your saved passwords, keys or connection settings.",
      closeAnytime:
        "Preparing can take a while. You can close this and come back.",
      keepsGoing: "You can close this and come back. It keeps going.",
      start: "Prepare my download",
      preparing: "Preparing your download…",
      stop: "Stop preparing",
      stopped: "Stopped. Nothing was prepared.",
      deleted: "The download was deleted. Nothing in your account was deleted.",
      singleFile: "Your download",
      download: "Download",
      downloaded: "Downloaded",
      lessThanMB: "less than 1 MB",
      keptWhileDownloading: "Kept for as long as a file is downloading.",
      allDownloaded:
        "Everything is downloaded. This copy is deleted in a few minutes; until then you can download any file again. Nothing in your account is deleted.",
      whatIsInside: "What is in it",
      deleteNow: "Delete this download",
      deleteFailed: "The download could not be deleted. Try again.",
      gone: "Your earlier download has been deleted. You can prepare a new one.",
      noSpace: `Your download cannot be prepared: ${product} is out of room. Ask an administrator.`,
      failed: "Your download could not be prepared. Try again.",
      tryAgain: "Try again",
      busy: "Other people's downloads are being prepared right now. Try again in a few minutes.",
      unavailable: "Downloading all your data is not offered here.",
      loadFailed: `${product} could not check on your download.`,
      conversationsProgress: (done: number, total: number) =>
        `Conversations: ${done} of ${total}`,
      filesProgress: (done: number, total: number) =>
        `Files: ${done} of ${total}`,
      ready: (time: string) =>
        `Your download is ready. It has everything up to ${time}.`,
      part: (number: number, count: number) => `Part ${number} of ${count}`,
      downloadPart: (number: number, count: number) =>
        `Download part ${number} of ${count}`,
      multiPart: (count: number) =>
        `It comes in ${count} files. ${count === 2 ? "Download both" : "Download each one"}, then open them into the same folder.`,
      megabytes: (amount: string) => `${amount} MB`,
      gigabytes: (amount: string) => `${amount} GB`,
      availableUntil: (time: string) =>
        `Kept until ${time}. Starting a download gives you more time.`,
      todayAt: (time: string) => `today at ${time}`,
      skipped: (count: number) =>
        `${count} ${count === 1 ? "item" : "items"} could not be included. A note inside the download says which and why.`,
      noSpaceAdmin: (provider: string) =>
        `Your download cannot be prepared: ${product} is out of room. Ask ${provider} for more room.`,
    },

    // Conversation
    reply: {
      copy: "Copy",
      copied: "Copied.",
      more: "More",
      menuTitle: "This reply",
      again: "Ask again",
      againDetail: "Writes a new reply to the same message",
      againFailed: "A new reply could not be started. Try again.",
      edit: "Edit my message and ask again",
      editDetail:
        "Files, memory and anything already done outside are not undone",
      branchDetail:
        "A new conversation of your own from this reply, with a copy of its files",
      stopped: "You stopped this reply.",
      stoppedDetail: "It is not complete.",
      stoppedBeforeReply: "You stopped this before a reply began.",
      reconnecting: "This reply is not complete yet.",
      reconnectingDetail: (product) =>
        `The connection was lost while it was being written. ${product} is trying to get the rest.`,
      interrupted: "This reply is not complete.",
      interruptedDetail:
        "The connection was lost while it was being written, and the rest could not be fetched.",
      working: "Working…",
      workingStep: (sentence) => `${sentence}…`,
      elapsedSeconds: (seconds) => `${seconds}s`,
      stepDidNotFinish: (sentence) => `Did not finish: ${sentence}`,
      showSteps: "Show the steps",
      hideSteps: "Hide the steps",
      stepCount: (count) => `${count} ${count === 1 ? "step" : "steps"}`,
      filesRead: (count) => `Read ${count} ${count === 1 ? "file" : "files"}`,
      filesCreated: (count) =>
        `Made ${count} ${count === 1 ? "file" : "files"}`,
      filesReadAndCreated: (read, created) =>
        `Read ${read} ${read === 1 ? "file" : "files"} and made ${created}`,
      tableName: (subject) =>
        `Table: ${subject}. Scroll sideways for more columns.`,
      tableHint: "More columns to the right. Scroll the table sideways.",
      tableEnd: "End of the table.",
      openFile: (name, kind) => `Open ${name}, ${kind}`,
      downloadFile: (name) => `Download ${name}`,
      downloadBoth: "Download both files",
      downloadAll: (count) => `Download all ${count} files`,
      word: "Word document",
      excel: "Excel spreadsheet",
      powerpoint: "PowerPoint presentation",
      pdf: "PDF",
      text: "Text document",
      picture: "Picture",
      genericFile: (extension) => `${extension} file`,
      unnamedKind: "File",
      shared: "Shared with everyone",
      saved: "In My files",
    },
    newChat: {
      heading: "New chat",
      gettingReady: (product: string) => `Getting ${product} ready…`,
      waitingToSend: (product: string) =>
        `You can start typing. Your message is sent when ${product} is ready and you press Send.`,
      attach: "Attach a file and ask about it",
      attachDetail: "A spreadsheet, a PDF, a document or a photo",
      voice: "Say it out loud",
      voiceDetail: "Your words are typed into the box for you to check",
      type: "Type a question",
      typeDetail: "Ask in your own words",
    },
    composer: {
      message: "Message",
      placeholder: "Type your message",
      attach: "Attach",
      attachTitle: "Attach a file",
      device: "Choose a file or take a photo",
      speak: "Speak your message",
      options: "Options for this message",
      optionsShort: "Options",
      modelAnswersOneWay: (model) =>
        `${model} answers one way. For a careful or thorough answer, choose another model.`,
      care: "How carefully to answer",
      quick: "Quick",
      quickHelp:
        "Answers at once. Good for simple questions; it can miss things on harder ones.",
      careful: "Careful",
      carefulHelp: "Thinks the task through before it answers. Slower.",
      thorough: "Thorough",
      thoroughHelp:
        "Makes a plan you can see and divides the work. Slowest. For large tasks with many steps.",
      advanced: "More settings",
      polish: "Improve the wording of my message",
      polishHelp: "You see the new wording before you send, and can undo it.",
      stop: "Stop",
      timing: "When to send your next message",
      queue: "Send after this reply",
      queueHelp:
        "Your message waits until the reply is finished. Files can go with it.",
      steer: "Use it in this reply",
      steerHelp: "Changes what is being written now. Text only.",
      queued: "Waiting. It is sent when this reply is finished.",
      steering: "Waiting to be used in this reply.",
      applied: "Used in the reply above.",
      unapplied: "Not used: the reply finished first.",
      notSent: "Not sent.",
      signedOut:
        "You have been signed out. Sign in again, then send it. Your message is kept here.",
      signIn: "Sign in",
      retry: "Send again",
      longTitle: "This conversation is getting long.",
      longDetail: "For a new subject, a new chat will answer better.",
      model: "Model",
      failed: "Your message is kept here. Try again.",
      answering: (setting) => `Options for this message. Answering: ${setting}`,
      attachFor: (name) => `Attach a file for ${name}`,
      limits: (count, single, total) =>
        `Up to ${count} files, ${single} each, ${total} together`,
      remove: (name) => `Remove ${name}`,
      stillWriting: (product) =>
        `${product} is still writing a reply in this conversation. Wait for it or stop it, then send again.`,
      offline: (product) =>
        `${product} cannot reach its server. Your message is kept here.`,
      notAdded: (name) => `${name} was not added.`,
      notAddedCount: (count) =>
        `${count} ${count === 1 ? "file was" : "files were"} not added.`,
      oneLimit: (size) =>
        `It is larger than ${size}, the most one file can be.`,
      countLimit: (count) =>
        `You can attach up to ${count} files to one message.`,
      totalLimit: (size) => `The files of one message can be ${size} together.`,
    },

    chatHeader: {
      downloadFile: (name) => `Download ${name}`,
      closeBrowser: "Close browser panel",
      more: "More for this conversation",
      files: "Files",
      filesTitle: "Files in this conversation",
      fileCount: (n) => (n === 1 ? "1 file" : `${n} files`),
      noFiles: "No files in this conversation yet.",
      download: "Download this conversation",
      markdown: "As text (Markdown)",
      json: "As data (JSON)",
      scheduled: "Scheduled tasks from this conversation",
      active: "Running",
      activeCount: (n) =>
        n === 1 ? "1 task is running" : `${n} tasks are running`,
      rename: "Rename this conversation",
      name: "Name",
      emptyName: "Type a name for this conversation.",
      delete: "Delete conversation…",
      deleteConfirm: (title) => `Delete “${title}”? This cannot be undone.`,
      deleted: "Conversation deleted.",
      share: "Share conversation with everyone…",
      shareHint: "Everyone at the company can read a copy",
      stopShare: "Stop sharing this conversation",
      sharedHint: "Shared with everyone at the company",
      shared: "Shared with everyone at the company, in Conversations.",
      unshared: "No longer shared.",
      outside:
        "For someone outside the company, use “Download this conversation” in this conversation's menu to download the transcript.",
      peopleControl: (n) => `People in this conversation: ${n}`,
      peopleCount: (n) => (n === 1 ? "1 person" : `${n} people`),
      openSynth: (name) => `Open ${name}'s page`,
      synthFiles: "This conversation's files",
      leave: "Remove from my list…",
      you: "(you)",
    },

    conversation: {
      noMessages: "No messages yet",
      startConversation: "Start a conversation to see messages here",
      branchCreated: "Conversation branch created",
      branchFailed: "Failed to branch conversation.",
      streamReplayGap:
        "Some live updates expired. The conversation was restored from saved state.",
      sandboxBusy:
        "Sandboxes are temporarily unavailable. Please try again shortly.",
      streamServerError: (status) =>
        `The service is temporarily unavailable (HTTP ${status}). Please try again.`,
      outlineLabel: "Conversation outline",
      outlineAttachmentFallback: "Image or file message",
    },

    // Chats
    chats: {
      searchChats: "Search chats",
      clearSearch: "Clear the search",
      emptyTitle: "No chats yet.",
      emptyHint: (product) => "Ask " + product + " something to start one.",
      loadFailed: "Chats could not be loaded.",
      today: "Today",
      yesterday: "Yesterday",
      moreForChat: (title) => "More for " + title,
      renameChatTitle: "Rename this chat",
      chatName: "Name",
      missingChatName: "Give the chat a name.",
      deleteChatAction: "Delete…",
      deleteChatTitle: "Delete this chat?",
      deleteChatHint:
        "The chat and its files are deleted and cannot be brought back. Files you saved to My files stay.",
      deletedChat: (title) => "Deleted “" + title + "”.",
      deleteChat: "Delete conversation?",
      deleteConfirm: (title) =>
        `Delete “${title}” and its side chats? This cannot be undone.`,
      deleteFailed: "Couldn't delete the conversation. Try again.",
      deleting: "Deleting…",
      conversations: "Conversations",
      messages: "Messages",
      userRole: "User",
      assistantRole: "Assistant",
      readingHistory:
        "Reading your earlier conversations. Results may be incomplete.",
      stillReading: "Still reading. Search again in a minute.",
      messagesUnavailable: "Message results are not available right now.",
      noMatchingMessages: "No matching messages.",
      messageContext: "Message context",
      openConversation: "Open conversation",
      messageUnavailable: "This message is no longer available.",
      contextFailed: "Couldn’t load the surrounding messages.",
      branchLabel: (title, parentTitle) => `${title}, branch of ${parentTitle}`,
      moreResults: "More results",
      moreResultsFailed: "Couldn’t load more results.",
      searchFailed: "Conversation search is unavailable.",
      retrySearch: "Try again",
      searching: "Searching…",
      noMatchingTitle: (query) => "No chat matches “" + query + "”.",
      loadingMore: "Loading more...",
      loadOlderChats: "Load older chats",
      pinChat: "Pin chat",
      unpinChat: "Unpin chat",
      pinFailed: "This chat could not be pinned. Try again.",
      unpinFailed: "This chat could not be unpinned. Try again.",
      pinChatFailed: "Failed to update pinned chat",
    },

    // Sidecar
    sidecar: {
      title: "Side chat",
      open: "Open side chat",
      close: "Close side chat",
      delete: "Delete side chat",
      deleteConfirm:
        "Are you sure you want to delete this side chat? This action cannot be undone. To simply hide it, use the side chat toggle in the header instead.",
      deleteSuccess: "Side chat deleted",
      deleteFailed: "Failed to delete side chat.",
      addToConversation: "Add to conversation",
      askInSideChat: "Ask in side chat",
      reference: "Reference",
      selectedTextFragment: "{count} selected text fragment",
      selectedTextFragments: "{count} selected text fragments",
      clearReferences: "Clear selected references",
      emptyTitle: "Ask a follow-up",
      emptyDescription: "Ask a follow-up grounded in the referenced text.",
      placeholder: "Ask a deeper follow-up...",
      send: "Send",
      sendFailed: "Failed to send side chat message.",
      noContext: "No context selected",
      continuing: "Continue in this side chat",
      selectionCrossesMessages:
        "Selection spans multiple messages. Select text within a single reply to quote it.",
    },

    // Channels
    channels: {
      title: "Channels",
      connect: "Connect",
      modify: "Modify",
      reconnect: "Reconnect",
      disconnect: "Disconnect",
      connected: "Connected",
      notConnected: "Not connected",
      pending: "Pending",
      revoked: "Disconnected",
      disabled: "Disabled",
      unconfigured: "Not configured",
      unavailable: "Channel connections are unavailable right now.",
      unavailableShort: "Unavailable",
      setupTitle: (name: string) => `Connect ${name}`,
      setupEditTitle: (name: string) => `Modify ${name}`,
      setupDescription:
        "Enter the values needed by this server process. They are not written to config.yaml.",
      saveAndConnect: "Save and connect",
      saveChanges: "Save changes",
      descriptions: {
        buzz: `Buzz channels and direct messages through your ${product} agent.`,
        telegram: `Telegram direct messages through your ${product} bot.`,
        slack: "Slack workspace messages and mentions.",
        discord: `Discord server messages through your ${product} bot.`,
        feishu: `Feishu and Lark messages through your ${product} app.`,
        dingtalk: `DingTalk Stream Push messages through your ${product} bot.`,
        wechat: `WeChat iLink messages through your ${product} bot.`,
        wecom: `WeCom messages through your ${product} AI bot.`,
      },
      connectedAs: (name: string) => `Connected as ${name}.`,
    },

    // Page titles (document title)
    pages: {
      appName: product,
      chats: "Chats",
      newChat: "New chat",
      untitled: "Untitled",
    },

    // Tool calls
    toolCalls: {
      moreSteps: (count: number) =>
        `${count} more step${count === 1 ? "" : "s"}`,
      lessSteps: "Less steps",
      executeCommand: "Ran a command",
      presentFiles: "Present files",
      showWebPage: "Offer a link to a page",
      proposeAssignment: "Propose an assignment",
      needYourHelp: "Need your help",
      useTool: (toolName: string) => `Use "${toolName}" tool`,
      searchFor: (query: string) => `Search for "${query}"`,
      searchForRelatedInfo: "Search for related information",
      searchForRelatedImages: "Search for related images",
      searchForRelatedImagesFor: (query: string) =>
        `Search for related images for "${query}"`,
      searchOnWebFor: (query: string) => `Search on the web for "${query}"`,
      viewWebPage: "View web page",
      listFolder: "List folder",
      readFile: "Read file",
      writeFile: "Write file",
      clickToViewContent: "Click to view file content",
      writeTodos: "Update to-do list",
      skillInstallTooltip: `Install skill and make it available to ${product}`,
      browserNavigate: (url: string) => `Open ${url} in browser`,
      browserNavigateGeneric: "Open page in browser",
      browserClick: "Click element in browser",
      browserType: "Type into browser field",
      browserSnapshot: "Read page in browser",
      browserGetText: "Read page text in browser",
      browserBack: "Go back in browser",
      browserScreenshot: "Capture browser screenshot",
      browserClose: "Close browser",
    },

    humanInput: {
      submitFailed: "Your answer was not sent. Try again.",
      answered: "Answered",
      pending: "Sending...",
      readOnly: "Read only",
      otherLabel: "Other answer",
      otherPlaceholder: "Type another answer...",
      submit: "Submit",
      emptyError: "Enter an answer before submitting.",
      requiredError: "Fill in all required fields before submitting.",
      requiredA11yLabel: "required",
      selectPlaceholder: "Select...",
      answeredValue: (value: string) => `Answered: ${value}`,
    },

    // Subtasks
    uploads: {
      filesFull: (file, support) =>
        `Your files are full, so ${file} was not added. Delete files in My files or delete old conversations, then try again. If that is not enough, ask ${support} for more room.`,
      uploading: "Uploading...",
      uploadingFiles: "Uploading files, please wait...",
      limitsHint: (
        maxFiles: number,
        maxFileSize: string,
        maxTotalSize: string,
      ) =>
        `Add attachments (up to ${maxFiles} files, ${maxFileSize} each, ${maxTotalSize} total). Most regular file types are supported; compress macOS .app bundles first.`,
      filesTooLarge: (files: string, maxFileSize: string) =>
        `Files exceeding the ${maxFileSize} per-file limit were not added: ${files}.`,
      tooManyFiles: (count: number, maxFiles: number) =>
        `${count} file${count === 1 ? " was" : "s were"} not added. You can attach up to ${maxFiles} files at once.`,
      totalSizeTooLarge: (count: number, maxTotalSize: string) =>
        `${count} file${count === 1 ? " was" : "s were"} not added. Attachments can total up to ${maxTotalSize}.`,
    },

    subtasks: {
      subtask: "Subtask",
      executing: (count: number) =>
        `Executing ${count === 1 ? "" : count + " "}subtask${count === 1 ? "" : "s in parallel"}`,
      in_progress: "Running subtask",
      completed: "Subtask completed",
      failed: "Subtask failed",
    },

    // Token Usage
    tokenUsage: {
      title: "Token Usage",
      label: "Tokens",
      input: "Input",
      output: "Output",
      total: "Total",
      view: "Display",
      unavailable:
        "No token usage yet. Usage appears only after a successful model response when the provider returns usage_metadata.",
      unavailableShort: "No usage returned",
      collecting: "Collecting tokens",
      note: "Header totals use persisted thread usage, plus visible in-flight usage while a run is still streaming. Per-turn and debug usage come from currently visible messages only. Totals may differ from provider billing pages.",
      presets: {
        off: "Off",
        summary: "Summary",
        perTurn: "Per turn",
        debug: "Debug",
      },
      presetDescriptions: {
        off: "Hide token usage in the header and conversation.",
        summary: "Show only the current conversation total in the header.",
        perTurn:
          "Show the header total and one token summary per assistant turn.",
        debug: "Show the header total and step-level token debugging details.",
      },
      finalAnswer: "Final answer",
      stepTotal: "Step total",
      sharedAttribution: "Shared across multiple actions in this step",
      subagent: (description: string) => `Subagent: ${description}`,
      startTodo: (content: string) => `Start To-do: ${content}`,
      completeTodo: (content: string) => `Complete To-do: ${content}`,
      updateTodo: (content: string) => `Update To-do: ${content}`,
      removeTodo: (content: string) => `Remove To-do: ${content}`,
    },

    contextUsage: {
      label: "Context",
      title: "Context window",
      badgeAriaLabel: (percentage: string) =>
        `Context window ${percentage}% full`,
    },

    // Shortcuts
    shortcuts: {
      searchActions: "Search actions...",
      noResults: "No results found.",
      actions: "Actions",
      keyboardShortcuts: "Keyboard Shortcuts",
      keyboardShortcutsDescription: `Navigate ${product} faster with keyboard shortcuts.`,
      openCommandPalette: "Open Command Palette",
      toggleSidebar: "Show or hide the menu",
    },

    // Settings
    settings: {
      providerEnablement: "Customization requires provider enablement.",
      customizationUnavailable:
        "This cannot be changed here. Ask an administrator.",
      title: "Settings",
      sections: {
        account: "Account",
        appearance: "Appearance",
        channels: "Channels",
        integrations: "Integrations",
        memory: "Memory",
        tools: "Tools",
        subagents: "Subagents",
        skills: "Skills",
        notification: "Notifications",
        customAgents: "Custom agents",
        about: "About",
        people: "People and seats",
        providerKeys: "Provider keys",
      },
      navigation: {
        sectionsLabel: "Sections of Settings",
        back: "Back to Settings",
        more: "More",
        administrators: "For administrators",
        system: "Same as this device",
        notificationsUnavailable: "Not available in this browser",
        notificationsBlocked: "Blocked in this browser",
        on: "On",
        off: "Off",
        telegramUnavailable: "Not set up for your company",
        telegramNotConnected: "Not connected",
        telegramWaiting: "Waiting for you to press Start",
        telegramDisconnected: "Disconnected",
        bots: (n: number) =>
          n === 1 ? "1 bot connected" : `${n} bots connected`,
        facts: (n: number) => (n === 1 ? "1 fact" : `${n} facts`),
        noFacts: "Nothing yet",
        reconnect: (n: number) =>
          n === 1 ? "1 needs reconnecting" : `${n} need reconnecting`,
        connected: (n: number) => `${n} connected`,
        noneConnected: "None connected",
        noConnectionsEnabled: "No services switched on",
        version: "Version",
        versionAndSupport: "Version and support",
        advanced: "For advanced use",
        seats: (n: number, m: number) => `${n} of ${m} seats in use`,
      },
      customAgents: {
        body: "A custom agent is a saved set of instructions, a model and tools for your own chats. It has no files or memory of its own, and only you use it. Most people need only synths.",
        open: "Open custom agents",
      },
      memory: {
        title: "Memory",
        description: `What ${product} has learned about you from your conversations. It uses this to answer you better.`,
        inShort: "In short",
        facts: "Facts",
        addFact: "Add a fact",
        factTitle: "A fact about you",
        editFactTitle: "Change this fact",
        addFactSuccess: "Added.",
        editFactSuccess: "Saved.",
        clearAll: "Forget everything",
        clearWarning:
          "Removes the summary and every fact. This cannot be undone.",
        clearAllConfirmTitle: `Forget everything ${product} remembers about you?`,
        clearAllSuccess: "Everything is forgotten.",
        factDeleteConfirmTitle: "Delete this fact?",
        factDeleteConfirmDescription:
          "It is removed at once and cannot be brought back.",
        factDeleteSuccess: "Deleted.",
        factContentLabel: `What ${product} should remember`,
        factValidationContent: `Write what ${product} should remember.`,
        noFacts: "No facts.",
        summaryReadOnly: `${product} writes this summary itself, and it cannot be changed here. “Forget everything” removes it.`,
        memoryFullyEmpty: `Nothing yet. ${product} adds to this as you use it. You can also add something yourself.`,
        searchPlaceholder: "Search what is remembered",
        noMatches: "Nothing matches.",
        loadFailed: "Memory could not be loaded.",
        changeUnconfirmed:
          "It is not confirmed that the change was saved. Press Try again; nothing is done twice.",
        addAction: "Add",
        change: "Change",
        deleteAction: "Delete fact",
        openConversation: "Open the conversation",
        unknownDate: "date unknown",
        clearAllConfirmDescription: (count) =>
          `This removes the summary and ${count} ${count === 1 ? "fact" : "facts"}. It cannot be undone. Your conversations, your files and what your synths remember are not touched.`,
        manualRow: (date) => `Added by you · ${date}`,
        conversationRow: (date) => `From a conversation · ${date}`,
        manualOrigin: (date) => `Added by you on ${date}.`,
        conversationOrigin: (date) => `From a conversation on ${date}.`,
        tryAgain: "Try again",
        markdown: {
          overview: "Overview",
          userContext: "User context",
          work: "Work",
          personal: "Personal",
          topOfMind: "Top of mind",
          historyBackground: "History",
          recentMonths: "Recent months",
          earlierContext: "Earlier context",
          longTermBackground: "Long-term background",
          updatedAt: "Updated at",
          facts: "Facts",
          empty: "(empty)",
          table: {
            category: "Category",
            confidence: "Confidence",
            confidenceLevel: {
              veryHigh: "Very high",
              high: "High",
              normal: "Normal",
              unknown: "Unknown",
            },
            content: "Content",
            source: "Source",
            createdAt: "CreatedAt",
            view: "View",
          },
        },
      },
      appearance: {
        namedTheme: "Theme",
        chooseTheme: "Choose a theme",
        sameVersions: "This theme looks the same in light and dark.",
        syncHint:
          "Your theme is the same wherever you sign in. Light or dark, and the language, are kept in this browser.",
        category: "Category",
        categoryCount: (category: string, count: number) =>
          `${category} (${count})`,
        themesIn: (category: string) => `Themes in ${category}`,
        defaultCategory: (category: string) => `${category} · the default`,
        theDefault: "The default",
        using: (theme: string) => `Using ${theme}.`,
        usingChanged: (theme: string, original: string) =>
          `Now using ${theme}. Before: ${original}.`,
        undo: "Undo",
        done: "Done",
        themeTitle: "Light or dark",
        system: "Same as this device",
        light: "Light",
        dark: "Dark",
        languageTitle: "Language",
        browserHint:
          "Light or dark, and the language, are kept in this browser.",
      },
      about: {
        askAdministrator:
          "If something is wrong or missing, ask an administrator.",
        providedBy: (provider) => `Provided to your company by ${provider}.`,
        support: "Service and support",
        opensSupport: (provider) => `Opens ${provider}'s support page`,
        version: "Version",
        copy: "Copy",
        copied: "Copied",
        copyFailed: "Could not copy the version.",
        versionHint: "They may ask you for this.",
        providerVersionHint: (provider) => `${provider} may ask you for this.`,
        unnamedProviderVersionHint:
          "Your service provider may ask you for this.",
      },
      tools: {
        connection: {
          givenCount: (n) =>
            `Switched on for ${n} ${n === 1 ? "synth" : "synths"}`,
          changedFor: (n) =>
            n === 1
              ? "Your change applies to 1 synth from its next action."
              : `Your change applies to ${n} synths from their next action.`,
          removeGiven: (name, n) =>
            n === 1
              ? `Remove “${name}”? Its tools will stop being available in chats, and 1 synth will lose this connection. If you add a connection with the same name later, its owner must switch it on again.`
              : `Remove “${name}”? Its tools will stop being available in chats, and ${n} synths will lose this connection. If you add a connection with the same name later, their owners must switch it on again.`,
          discardJson: "Discard form changes and open JSON",
          changed:
            "This connection changed while you were editing. Open it again to see its current settings.",
          add: "Add connection",
          edit: "Edit connection",
          formDescription: "Connect an outside service using its MCP address.",
          name: "Name",
          url: "Address",
          token: "Token (optional)",
          description: "Description (optional)",
          tokenHelp:
            "The service sees actions as the account this token belongs to. Use a service account.",
          more: "More options",
          transport: "Transport",
          http: "Standard (HTTP)",
          sse: "Server-sent events (SSE)",
          json: "Paste a JSON definition instead",
          saveCheck: "Save and check",
          check: "Check",
          checking: "Checking the connection…",
          saved: "Saved.",
          unavailable: "Could not complete the check.",
          nameRule: "Use 1–48 letters, digits, hyphens or underscores.",
          duplicate: "This connection name is already in use.",
          secureAddress: "Enter an HTTPS address without embedded credentials.",
          tokenFormat:
            "Use plain ASCII without line breaks, control characters or spaces at either end.",
          literal: "Enter a literal value without a leading $.",
          reasons: {
            unreachable: "Nothing answered at this address.",
            refused:
              "The connection was refused. Check that it is enabled and that its credentials are accepted.",
            "not-mcp": "The service did not return an MCP response.",
            timeout: "The service did not answer in time.",
            "bad-token-format": "The stored token has an unsupported format.",
            "address-not-public":
              "The service address is unavailable under the deployment’s connection policy.",
          },
          connected: (n) =>
            n === 1 ? "Connected. 1 tool." : `Connected. ${n} tools.`,
        },
        title: "Tools",
        description:
          "Personal chats, custom agents and schedules use their configured connections.",
        agentGrantScope:
          "A synth's owner switches company connections on for that synth on its Settings tab. A connection switched on works in every conversation and assignment of that synth.",
        adminRequired: "Admin privileges are required to manage MCP tools.",
        empty: "Nothing has been added by address.",
        addServer: "Add server",
        addServerDescription:
          "Paste the JSON definition published by the MCP server. Both a bare server map and one wrapped in `mcpServers` are accepted. Existing names must be changed through Edit.",
        addServerPlaceholder: `{
  "mcpServers": {
    "my-server": {
      "command": "npx",
      "args": ["-y", "@my-org/my-mcp-server"]
    }
  }
}`,
        serverDefinitionLabel: "MCP server JSON definition",
        definitionEmpty: "Paste an MCP server definition.",
        definitionInvalidJson: "Enter valid JSON.",
        definitionRootNotObject:
          "Enter a JSON object describing one or more MCP servers.",
        definitionNoServers: "No MCP server was found in the definition.",
        definitionServerNotObject:
          'The configuration for server "{name}" must be a JSON object.',
        editServer: "Edit MCP server",
        editServerDescription:
          'Edit the complete JSON definition for "{name}". The server name is fixed; add a new server and remove this one to rename it.',
        editSingleServer: "Edit exactly one MCP server at a time.",
        editServerNameMismatch:
          'Keep the existing server name "{name}" while editing.',
        serverAlreadyExists:
          'MCP server "{name}" already exists. Use Edit instead.',
        removeServer: "Remove MCP server",
        removeServerDescription:
          'Remove "{name}"? Its tools stop being available in chats, to custom agents and to synths.',
        unnamedServer: "(empty name)",
      },
      subagents: {
        title: "Subagents",
        description:
          "Reusable workers that the Lead Agent and permitted Custom Agents can delegate bounded tasks to.",
        executionNote:
          "Each invocation starts a fresh temporary context with no persistent chat or memory and cannot ask the user follow-up questions. A system prompt changes behavior; tools and skills grant actual capabilities.",
        adminNote:
          "You can view the catalog. Only administrators can add, edit, enable, or delete subagents.",
        create: "Add subagent",
        empty: "No subagents are available.",
        sourceBuiltin: "Built-in",
        sourceConfig: "config.yaml",
        sourceManaged: "Managed",
        conflict: "Name conflict — excluded from runtime",
        overridden: "Some runtime values are overridden by config.yaml",
        createTitle: "Add managed subagent",
        editTitle: "Edit managed subagent",
        name: "Name",
        nameHint: "Use letters, numbers, and hyphens only.",
        displayName: "Display name",
        descriptionLabel: "Delegation description",
        systemPrompt: "System prompt",
        model: "Model",
        inheritModel: "Inherit from caller",
        tools: "Allowed tools (comma-separated)",
        skills: "Skills (comma-separated)",
        listModeAll: "Inherit all available",
        listModeNone: "Allow none",
        listModeSelected: "Allow selected names",
        listNamesPlaceholder: "Comma-separated names",
        maxTurns: "Maximum turns",
        timeout: "Timeout (seconds)",
        created: "Subagent created",
        saved: "Subagent saved",
        deleted: "Subagent deleted",
        deleteConfirm:
          "Delete this managed subagent? Custom Agents may keep referencing its name, and recreating the same name will reconnect those bindings. This cannot be undone.",
        bindingTitle: "Subagent access",
        bindingDescription:
          "Choose which subagents this Custom Agent may invoke. This is enforced by the server.",
        allAllowed: "All enabled subagents",
        noneAllowed: "No subagents",
        selectedAllowed: "Selected subagents",
        missing: "Missing or unavailable; deselect to remove",
      },
      channels: {
        title: "Channels",
        description: `Connect IM accounts that can send messages to ${product} from outside the browser.`,
        disabled:
          "Channel connections are not enabled on this server. Ask an administrator to enable channel_connections.",
      },
      integrations: {
        title: "Integrations",
        description:
          "Connect third-party tools and work platforms so agents can use them directly.",
        refresh: "Refresh",
        install: "Install",
        reinstall: "Reinstall",
        installing: "Installing...",
        ready: "Ready",
        pending: "Pending",
        available: "Available",
        unavailable: "Unavailable",
        connected: "Connected",
        loadFailed: "Failed to load integration status",
        adminRequired: "Admin privileges are required to install integrations.",
        lark: {
          title: "Lark / Feishu CLI",
          description:
            "Install the official Lark/Feishu agent skills and let agents use Lark after authorization.",
          skillPack: "Skill pack",
          gatewayCli: "Gateway CLI",
          auth: "Auth",
          sandboxRuntime: "Sandbox runtime",
          sandboxRuntimeInitContainer: "Provisioned by init container",
          sandboxRuntimeBroker: "Provisioned by broker sidecar",
          sandboxRuntimeGatewayDownload: "Provisioned by Gateway",
          sandboxRuntimeNotReady:
            "Not ready — lark-cli may be missing at chat time",
          notInstalled: "Not installed",
          skillsInstalled: (installed, expected) =>
            `${installed}/${expected} skills installed`,
          installedVersion: (version) => `Installed: ${version}`,
          updateAvailable: (version) =>
            `Update available: ${version} — admin reinstall updates the managed Gateway CLI and skill pack`,
          runtimeVersionMismatch:
            "Skill pack version differs from the Gateway runtime lark-cli; admin reinstall attempts to update the managed Gateway CLI and realign the skill pack",
          authNotConfigured: "Not connected",
          authConfigured: "Credentials configured (not live-verified)",
          authConfiguredFor: (user) =>
            `${user} · credentials configured (not live-verified)`,
          connect: "Connect Lark",
          authStarting: "Opening connection link...",
          checkingConnection: "Checking connection...",
          connectedAction: "Reconnect Lark",
          requestPermissions: "Request permissions",
          alreadyConnected:
            "Lark is already connected. If authorization expires, refresh the status and reconnect.",
          changeAppButton: "Change Lark app",
          changeAppTitle: "Switch to a different Lark app",
          changeAppDescription: `Point your ${product} account at a different Lark/Feishu app. This only affects your account; other users are not changed.`,
          changeAppIdLabel: "App ID",
          changeAppSecretLabel: "App Secret",
          changeAppAuthResetNote:
            "Switching revokes the previous app's authorization. You will authorize the new app next.",
          changeAppSubmit: "Switch app",
          changeAppReRegister: "Re-register in browser",
          changeAppSwitched:
            "Lark app switched. Reconnect to authorize the new app.",
          brandFeishu: "Feishu",
          brandLark: "Lark",
          connectionStarted: "Connection link opened",
          connectionReady: "Connection is ready. Opening authorization...",
          authStarted: `Authorization page opened. ${product} will detect completion automatically.`,
          authorizationStillPending: `Authorization is not complete yet. Finish it in the browser; ${product} keeps checking automatically. You can click "I completed authorization" if the page does not update.`,
          permissionTitle: "Authorization scope",
          permissionDescription: `By default, ${product} only completes the base sign-in and does not request any business permissions. Select the domains you need here; connected users can re-authorize to add more (scopes accumulate).`,
          authDomains: {
            calendar: {
              label: "Calendar",
              description:
                "Events, free/busy, RSVP, and meeting-room scheduling.",
            },
            im: {
              label: "Messenger",
              description:
                "Send/reply messages, manage group chats, search history, download media.",
            },
            docs: {
              label: "Docs",
              description: "Create, read, update, and search documents.",
            },
            drive: {
              label: "Drive",
              description:
                "Upload/download files, search docs & wiki, manage comments.",
            },
            sheets: {
              label: "Sheets",
              description:
                "Read, write, append, find, and export spreadsheets.",
            },
            base: {
              label: "Base",
              description:
                "Bitable tables, fields, records, views, dashboards, and workflows.",
            },
            wiki: {
              label: "Wiki",
              description: "Knowledge spaces, nodes, and wiki documents.",
            },
            task: {
              label: "Tasks",
              description:
                "Tasks, task lists, subtasks, comments, and reminders.",
            },
            mail: {
              label: "Mail",
              description:
                "Browse, search, read, send, reply, forward, and manage drafts.",
            },
            vc: {
              label: "Meetings",
              description:
                "Meeting records, minutes artifacts, and recordings.",
            },
            minutes: {
              label: "Minutes",
              description: "Meeting minutes content and transcripts.",
            },
            note: {
              label: "Notes",
              description: "Meeting notes and related content.",
            },
            slides: {
              label: "Slides",
              description: "Presentations and slide content.",
            },
            markdown: {
              label: "Markdown",
              description:
                "Create, fetch, patch, and overwrite Drive-native .md files.",
            },
            mindnotes: {
              label: "Mind notes",
              description: "Mind notes content.",
            },
            contact: {
              label: "Contacts",
              description:
                "Look up users by name/email/phone and read profiles.",
            },
            approval: {
              label: "Approval",
              description:
                "Query and act on approval tasks; cancel and CC instances.",
            },
            attendance: {
              label: "Attendance",
              description: "Query personal attendance check-in records.",
            },
            okr: {
              label: "OKR",
              description:
                "Objectives, key results, alignments, indicators, and progress.",
            },
            event: {
              label: "Events",
              description:
                "Subscribe to and consume real-time platform events.",
            },
            apps: {
              label: "Apps",
              description:
                "Create Spark/Miaoda apps, publish sites, and manage access scope.",
            },
            all: {
              label: "All",
              description:
                "Request every business domain supported by lark-cli. Use this only when the missing permission is unclear.",
            },
          },
          customScopeLabel: "Exact OAuth scope",
          customScopePlaceholder: "For example calendar:calendar.event:read",
          customScopeDescription:
            "Advanced: if an error reports a missing scope, paste it here. Examples: calendar:calendar.event:read, calendar:calendar.free_busy:read.",
          openConnectionLinkTitle: "Continue connecting Lark",
          openConnectionLinkDescription:
            "The first connection needs one browser confirmation from Lark. Open the link below and finish the prompt, then return here to continue authorization.",
          openAuthLinkTitle: "Authorize Lark in your browser",
          openAuthLinkDescription: `Open the link below to authorize. ${product} keeps checking automatically and will save the connection after approval.`,
          waitingAuthTitle: "Waiting for Lark authorization",
          waitingAuthDescription: `Finish authorization in the browser page that just opened. ${product} will update this panel automatically; the button below is only a fallback.`,
          openAuthLink: "Open link",
          copyAuthLink: "Copy link",
          completeAuth: "I completed authorization",
          continueAuth: "I completed browser confirmation, continue",
          preparingAuthorization: "Preparing authorization...",
          completingAuth: "Checking...",
          authExpiresIn: (seconds) =>
            `This link expires in about ${seconds} seconds.`,
          installingTitle: "Installing official skill pack",
          installingDescription:
            "This usually finishes within 30 seconds; slower networks may take about 1 minute. The status refreshes automatically when installation completes.",
          installNextTitle: "Install the official skill pack first",
          installNextDescription:
            "After installation, /lark-doc, /lark-im, /lark-sheets and related skills appear in the skill index.",
          cliNextTitle: "Install Gateway CLI",
          cliNextDescription:
            "The skill pack is installed, but the Gateway cannot find lark-cli. Admin reinstall attempts to download the managed Gateway CLI; offline deployments can use an image with @larksuite/cli built in.",
          configuredTitle: "Lark credentials are configured locally",
          configuredDescription:
            "Credentials are present, but their current validity has not been checked with Lark. Reconnect to refresh and live-verify authorization.",
          connectedTitle: "Lark authorization is live-verified",
          connectedDescription:
            "The current user's authorization was verified with Lark during this connection flow. Reconnect whenever you need to refresh it or add permissions.",
          authNextTitle: "Complete browser authorization next",
          authNextDescription: `Click “Connect Lark”; ${product} checks the current status first and opens browser authorization only when disconnected or expired.`,
        },
      },
      skills: {
        provided: "Provided",
        bundledPublic: "Bundled public skill",
        publicToggleScope:
          "Turning a bundled public skill on or off affects everyone in this deployment.",
        privateSkills: "Private",
        cloneProvided: "Copy provided skill",
        cloneTitle: "Create a private skill copy",
        cloneDescription:
          "The provided skill stays unchanged. Your copy belongs to your workspace.",
        sourceLabel: "Provided skill",
        nameLabel: "Private name",
        overrideLabel: "Override the provided name in my workspace",
        overrideDescription: `This changes which version you use. The version that came with ${product} stays unchanged.`,
        copyAction: "Create private copy",
        copyPending: "Creating copy…",
        sourcePlaceholder: "Choose a provided skill",
        previewFiles: "{count} files in this copy",
        privateOrigin: "Private copy of {name}",
        baselineOverride: "Overrides the provided version in your workspace",
        copySuccess: "Private copy created.",
        archiveOverride:
          "Allow this archive to override a provided name in my workspace",
        title: "Agent Skills",
        description:
          "Manage the configuration and enabled status of the agent skills.",
        createSkill: "Create skill",
        emptyTitle: "No agent skill yet",
        emptyDescription:
          "Create a draft, copy a provided skill, or import a .skill archive into your workspace.",
        emptyButton: "Create Your First Skill",
        adminRequired: "Sign in to access your private skills.",
        installAdminRequired:
          "Your provider must enable private skill management for your account.",
        installUnavailable:
          "Installing a skill of your own is not switched on for your account. Ask an administrator.",
        installFromFile: "Install .skill",
        installingArchive: "Installing...",
        invalidArchive: "Choose a file with the .skill extension.",
        archiveTooLarge: "The skill archive must be 100 MiB or smaller.",
        installFailed: "Failed to install the skill archive.",
      },
      notification: {
        title: "Tell me when an answer is ready",
        description:
          "A notification from this browser, only while you are looking at something else.",
        requestPermission:
          "The first time you switch this on, the browser asks you to allow notifications.",
        denied: `This browser is blocking notifications from ${product}.`,
        deniedHint:
          "Allow them for this site in the browser's settings, then come back here.",
        testButton: "Send a test notification",
        testTitle: product,
        testBody: "This is a test notification.",
        notSupported: "This browser cannot show notifications.",
        notSupportedHint: "There is nothing to switch on here.",
        sent: "Sent. It shows outside this window.",
        browserHint:
          "This setting is kept in this browser. Other browsers and devices you use have their own.",
      },
      account: {
        seats: (count, max) =>
          count > max
            ? `${count.toLocaleString()} accounts, ${max.toLocaleString()} seats. Each account takes one seat, and the accounts beyond the seats work without files.`
            : `${count.toLocaleString()} of ${max.toLocaleString()} seats are in use. Each account takes one seat.`,
        noSeats: (max, provider) =>
          `All ${max === null ? "" : max.toLocaleString() + " "}seats are in use, so no account can be added. Ask ${provider} for more seats, or tell ${provider} whose account is no longer needed.`,
        noSeatsSignOn: (max, provider) =>
          `All ${max.toLocaleString()} seats are in use, so nobody new can sign in. Ask ${provider} for more seats, or tell ${provider} whose account is no longer needed.`,
        companySignInNamed: (name) =>
          `You sign in with your company account (${name}). Your name and your password are kept there, not in ${product}.`,
        companySignIn: `You sign in with your company account. Your name and your password are kept there, not in ${product}.`,
        passwordSignIn: "You sign in with this address and a password.",
        administrator: "You are an administrator at your company.",
        downloadHint: `A copy of what you have in ${product}`,
        changePasswordTitle: "Change password",
        currentPassword: "Current password",
        newPassword: "New password",
        passwordHint: "At least 8 characters.",
        showPasswords: "Show the passwords",
        passwordSessions: "Changing it signs you out in every other browser.",
        passwordCurrentRequired: "Type your current password.",
        passwordTooShort: "Use at least 8 characters.",
        passwordCurrentWrong: "That is not your current password.",
        passwordTooCommon: "That password is too common. Choose another.",
        passwordFailed: "Your password could not be changed. Try again.",
        passwordChangedSuccess:
          "Your password is changed. Other browsers where you were signed in are signed out.",
        networkError: "Network error. Please try again.",
        signOut: "Sign out",
        signOutHint:
          "Signs you out in this browser. Other browsers and devices stay signed in.",
        addPersonTitle: "Add a person",
        addPersonDescription:
          "Create an account for someone on your team. They sign in once with a one-time password and then choose their own.",
        addPersonEmail: "Their email address",
        addPersonSubmit: "Add person",
        addPersonAdding: "Adding...",
        addPersonAdded: "Added {email}.",
        addPersonOneTimePassword: "One-time password",
        addPersonHandOver:
          "Give this to them yourself. It is shown only now, and it stops working as soon as they choose their own password.",
        addPersonCopy: "Copy",
        addPersonCopied: "Copied",
        addPersonAnother: "Add another person",
      },
      providerKeys: {
        title: "Provider keys",
        description:
          "The keys your AI models and web search use. A key you set here replaces the workspace key from the next message. Saved keys are never shown again. Testing is optional; saving does not test the key.",
        loading: "Checking provider keys…",
        loadError: "Provider keys could not be checked. Try again.",
        retry: "Retry",
        groupModels: "AI models",
        groupTools: "Web search and fetch",
        sourceProduct: "Your key",
        sourceEnvironment: "Set up for you",
        sourceNone: "No key",
        unreadable: "Saved key can't be read",
        unreadableHint:
          "The key saved here can't be opened with this workspace's encryption key, so this provider has no key until you set it again. Removing it goes back to the key your workspace was set up with, if there is one.",
        unreadableHintHostSetting:
          "Your saved key is still stored, but this workspace can't open it right now, so this provider has no key. It works again once whoever hosts your workspace restores its key encryption setting. Removing it discards it for good.",
        refusalNoWrappingKey:
          "Keys can't be saved here right now: this workspace's key encryption isn't set up. Whoever hosts your workspace needs to set it.",
        refusalWrappingKeyInvalid:
          "Keys can't be saved here right now: this workspace's key encryption setting isn't valid. Whoever hosts your workspace needs to fix it.",
        refusalOperatorModelFile:
          "Whoever hosts your workspace chooses its AI models, so provider keys are managed there, not here.",
        renderRefused:
          "This key couldn't be saved: your workspace's setup doesn't accept it. Nothing was changed.",
        removeConfirm:
          "Remove the {provider} key? It can't be shown again, so using it later means pasting it again.",
        changed: "Changed {date} by {who}",
        set: "Add key",
        replace: "Replace key",
        remove: "Remove",
        save: "Save key",
        saving: "Saving...",
        cancel: "Cancel",
        keyLabel: "{provider} key",
        keyPlaceholder: "Paste the key",
        test: "Test key",
        testing: "Testing…",
        testHint:
          "Optional: sends a short request to the provider without saving the key. Provider charges may apply.",
        testAccepted: "The provider accepted this key. It has not been saved.",
        testRejected:
          "The provider rejected this key. You can edit it or save it anyway.",
        testInconclusive:
          "The provider could not confirm this key. You can retry or save it anyway.",
        testTimeout:
          "The provider did not answer in time. Try again or save the key anyway.",
        testRateLimited:
          "The provider is limiting requests. Wait a little, then retry, or save the key anyway.",
        testNotTestable:
          "This provider cannot test keys here. You can still save the key.",
        testError:
          "The key test could not be completed. You can retry or save it anyway.",
        saved: "Saved. Your next message uses your {provider} key.",
        removedToEnvironment:
          "Removed. {provider} is back on the key your workspace was set up with.",
        removedToNone: "Removed. {provider} has no key now.",
        recentChanges: "Recent changes",
        eventAdded: "{who} added the {provider} key",
        eventReplaced: "{who} replaced the {provider} key",
        eventRemoved: "{who} removed the {provider} key",
      },
      acknowledge: {
        emptyTitle: "Acknowledgements",
        emptyDescription: "Credits and acknowledgements will show here.",
      },
    },
    login: {
      signInTitle: "Sign in",
      createAccountTitle: "Create a new account",
      email: "Email address",
      password: "Password",
      signupEmail: "Email",
      signupEmailPlaceholder: "you@example.com",
      signupPasswordPlaceholder: "•••••••",
      showPassword: "Show",
      hidePassword: "Hide",
      rememberMe: "Keep me signed in on this device",
      rememberMeDescription: "Leave this off on a computer you share.",
      setupRememberMe: "Keep me signed in",
      setupRememberMeDescription: `Keep this browser session when possible. ${product} stores only your email, never your password.`,
      pleaseWait: "Please wait...",
      signIn: "Sign in",
      setupSignIn: "Sign In",
      signingIn: "Signing in…",
      createAccount: "Create Account",
      createAdminAccount: "Create admin account",
      adminSetupRequiredTitle: "Administrator setup is required",
      adminSetupRequiredDescription: `${product} needs an administrator account before new regular accounts can be created.`,
      orContinueWith: "Or continue with",
      companyAccount: "Use your company account.",
      continueWith: (name: string) =>
        name ? `Continue with ${name}` : "Continue",
      opening: (name: string) => (name ? `Opening ${name}…` : "Opening…"),
      troubleSigningIn:
        "Trouble signing in? Ask an administrator at your company.",
      signedOut: "You signed out.",
      noAccountSignUp: "Don't have an account? Sign up",
      haveAccountSignIn: "Already have an account? Sign in",
      networkError: "Network error. Please try again.",
      serviceUnavailableTitle: "Service temporarily unavailable",
      serviceUnavailableDescription:
        "The Gateway is taking too long to respond. Check that it is running, then try again.",
      retry: "Try again",
      offlineBody:
        "You cannot sign in until the server answers. This page tries again by itself every few seconds.",
      offlineCountdown: (seconds: number) =>
        `Trying again in ${seconds} seconds.`,
      offlineTrying: "Trying now…",
      emailRequired: "Type your email address.",
      passwordRequired: "Type your password.",
      invalidCredentials: [
        "That address and password do not match.",
        "Check both and try again.",
      ],
      tooManyTries: ["Too many tries.", "Wait a few minutes, then try again."],
      passwordsUnavailable: [
        `${product} cannot sign anyone in right now.`,
        "Try again in a minute.",
      ],
      failed: ["Sign-in did not finish.", "Try again."],
      accessOff: [
        `Your access to ${product} is turned off.`,
        "Ask an administrator at your company if you need it back.",
      ],
      noAccess: [
        `You have no access to ${product}.`,
        "Ask an administrator at your company.",
      ],
      noSeats: [
        "Every seat at your company is taken,",
        "so a new account cannot sign in. Ask an administrator at your company.",
      ],
      emailUnusable: [
        `Your company account did not give ${product} an email address it can use.`,
        "Ask an administrator at your company.",
      ],
      emailTaken: [
        "That email address already belongs to another account here.",
        "Ask an administrator at your company.",
      ],
      companyAccountDenied: [
        "This account cannot sign in with the company account.",
        "Ask an administrator at your company.",
      ],
      noSignInOffered: [
        `${product} has no way to sign you in right now.`,
        "Ask an administrator at your company.",
      ],
    },
    telegramBots: {
      policy: {
        heading: "Telegram",
        count: ({ name, connected, people }) =>
          connected === 0
            ? `Nobody has connected a Telegram bot to ${name} yet.`
            : `${connected} of ${people} people who can use ${name} ${connected === 1 ? "has" : "have"} connected a Telegram bot.`,
        label: ({ name }) => `May people chat with ${name} on Telegram?`,
        allowed: {
          title: "Yes",
          help: ({ name }) =>
            `Everyone who can use ${name} may connect a Telegram bot. What ${name} sends there can be forwarded and saved like any Telegram message.`,
        },
        protected: {
          title: "Yes, without forwarding or saving",
          help: ({ name }) =>
            `Telegram stops people from forwarding or saving what ${name} sends, files included. Messages ${name} sends first show their details only after a tap; an answer to a person's own message is shown as usual. A person who needs a file outside Telegram opens the file in ${product}. A screenshot is still possible.`,
        },
        off: {
          title: "No",
          help: ({ name }) =>
            `Nobody chats with ${name} on Telegram. Bots already connected stop answering and say why once. Conversations in ${product} go on as before.`,
        },
        save: "Save",
        offConfirm: {
          title: ({ name }) => `Turn Telegram off for ${name}?`,
          none: "Nobody has connected a bot yet. Nobody will be able to connect one.",
          some: ({ count }) =>
            count === 1
              ? "1 bot stops answering now, and the owner is told once in Telegram. Turning Telegram on again brings the bot back without a new set-up."
              : `${count} bots stop answering now, and each owner is told once in Telegram. Turning Telegram on again brings the bots back without a new set-up.`,
          button: "Turn off",
        },
        saved: {
          allowed: ({ name }) => `Saved. Telegram is available for ${name}.`,
          protected: ({ name }) =>
            `Saved. From now on Telegram stops forwarding and saving of what ${name} sends. Messages ${name} sends first show their details only after a tap; an answer to a person's own message is shown as usual. Messages already sent are not affected.`,
          off: ({ name }) => `Saved. ${name}'s Telegram bots have stopped.`,
        },
        failed: "The setting could not be saved. Try again.",
      },
      sectionLabel: "Telegram",
      chatName: `${product}`,
      list: {
        intro: `${product} and each of your synths can have a separate bot in your Telegram: a chat that answers only you.`,
        introWithCustomAgents: `${product}, each of your synths and each custom agent can have a separate bot in your Telegram: a chat that answers only you.`,
        count: ({ used, limit }) =>
          `${used} of ${limit} ${limit === 1 ? "bot" : "bots"}`,
      },
      kind: {
        synth: "Your synth",
        synthOwned: ({ owner }) => `Synth, owned by ${owner}`,
        synthOwnerless: "Synth, no owner",
        custom_agent: "Custom agent",
      },
      row: {
        lastUsed: ({ date, time }) => `Last message ${date} at ${time}`,
        lastToday: ({ time }) => `Last message today at ${time}`,
        menuTitle: ({ name }) => `${name}'s bot`,
        neverUsed: "No message yet",
        menu: ({ name }) => `More actions for ${name}'s bot`,
      },
      short: {
        none: "not connected",
        connected: "connected",
        waiting: "waiting for Start",
        attention: "needs attention",
        off: "turned off",
      },
      card: {
        state: ({ state }) => `Telegram: ${state}`,
      },
      page: {
        label: "Telegram",
        renameNote: ({ name }) =>
          `Renaming ${name} also renames ${name}'s Telegram bots.`,
        deleteNote: ({ name, count }) =>
          `${count} Telegram ${count === 1 ? "bot" : "bots"} connected to ${name} ${count === 1 ? "stops" : "stop"} answering.`,
      },
      action: {
        settings: "Telegram settings",
        connect: "Connect Telegram",
        open: "Open in Telegram",
        openChat: "Open the chat",
        newLink: "Get a new link",
        reconnect: "Reconnect",
        pasteToken: "Paste a new token",
        applyProfile: "Apply name and picture again",
        otherAccount: "Connect a different Telegram account",
        disconnect: "Disconnect",
        remove: "Remove bot",
        tryAgain: "Try again",
        tryNow: "Try now",
        thatWasMe: "That was me",
        useHere: "Use it here",
      },
      offer: {
        tip: ({ name }) => `Chat with ${name} on Telegram.`,
        chatTitle: `Take ${product} with you`,
        chatBody: `Chat with ${product} on Telegram: ask, send files and get answers on your phone. A few minutes to set up.`,
        later: "Not now",
      },
      sidebar: {
        label: "Telegram",
        connect: "Connect",
        connected: ({ count }) => `${count} connected`,
        attention: ({ count }) => `${count} to check`,
        waiting: "Press Start",
        paused: "Paused",
      },
      notice: {
        agentDeleted: ({ name }) =>
          `${name} was deleted, and the Telegram bot for ${name} was disconnected. You can delete the leftover bot in BotFather with /deletebot.`,
      },
      setup: {
        protected: ({ name }) =>
          `${name}'s owner has switched off forwarding and saving for ${name} on Telegram. Messages ${name} sends first show their details only after a tap.`,
        title: ({ name }) => `Connect ${name} to Telegram`,
        step: ({ number }) => `Step ${number} of 3`,
        continue: "Continue",
        intro: ({ name }) =>
          `${name} gets a bot in your Telegram: a chat that answers only you. This takes a few minutes.`,
        fault:
          "This bot cannot connect right now. What it needs is in your Telegram settings.",
        onPhone: "Telegram only on your phone? Do this set-up there.",
        onPhoneLink: "Continue on your phone",
        onPhoneQr:
          "Scan with your phone's camera and sign in; this set-up opens there.",
        before: {
          synth: ({ name }) =>
            `Only you and ${name} can read this conversation, here and in ${product} on the web. Nobody can be added to it. Files ${name} saves to its library can be opened by everyone ${name} is shared with.`,
          title: "Before you connect",
          points: [
            `Everything you and ${product} send there, including files and voice notes, passes through Telegram's servers and stays in your Telegram account until you delete it.`,
            `Bot chats are not end-to-end encrypted, so Telegram can read them, and ${product} cannot delete them for you.`,
            "A notification can show the start of a message on a locked phone. Telegram and your phone can hide previews.",
            "Anyone who can open your Telegram can write to your bots as you. Use a screen lock.",
            "If you lose your phone, end its session from another device (Telegram, Settings, Devices) and disconnect your bots here.",
          ],
          voice: ({ transcriber }) =>
            `Voice notes are turned into text by ${transcriber}, after you agree to that service in the chat. If the service changes, you are asked again. ${product} does not keep the recording.`,
          again:
            "What Telegram can read is explained under “Before you connect”.",
          show: "Read it",
        },
        step1: {
          title: "Create the bot in Telegram",
          intro:
            "You create it with BotFather, Telegram's own tool. The button below copies a username for the bot and opens BotFather. There:",
          haveToken: "I already have the token",
          copiedMark: "Copied",
          open: "Copy username and open BotFather",
          copied: ({ username }) =>
            `Copied ${username}. BotFather opens in Telegram.`,
          a: "Press Start if you see it, then send /newbot.",
          b: ({ botName }) =>
            `BotFather asks for a name. Type ${botName}. A typo does not matter: ${product} sets the final name and picture.`,
          c: ({ username }) =>
            `BotFather asks for a username. Paste the one copied: ${username}`,
          copyAgain: "Copy",
          another: "Another username",
          d: "BotFather answers with a token, a long code with a colon in it. Tap the token to copy it, then come back to this page.",
          public:
            "The bot's name and picture can be seen by anyone on Telegram who finds the bot.",
          helpTitle: "Something went wrong in BotFather?",
          helpTaken:
            "If BotFather says the username is taken, get another one here and paste that.",
          helpTooMany:
            "If BotFather says you have too many bots: Telegram allows 20 per account. Delete one you no longer use with /deletebot.",
          helpCopy:
            "If tapping the token does not copy it, press and hold the message and choose Copy. Pasting BotFather's whole message works too.",
        },
        step2: {
          title: "Paste the token",
          back: "See the BotFather steps again",
          label: "Bot token",
          placeholder: "123456789:AAE…",
          paste: "Paste",
          check: "Check",
          hint: `${product} keeps the token encrypted and never shows it again.`,
          checking: "Checking with Telegram…",
        },
        timezone: {
          ask: "Your browser did not say which time zone you are in. Choose it:",
          label: "Time zone",
        },
        step3: {
          title: "Open the chat and press Start",
          qr: "Or scan this with your phone to open the chat there.",
          chatIntro: ({ username }) =>
            `This is @${username}. Telegram lets a bot write to you only after you press Start once.`,
          waiting: "Waiting for you to press Start in Telegram…",
          hint: "Nothing happening? Use the button on this page, not the link BotFather sent, then press Start at the bottom of the chat.",
          expired: "This link has expired. Get a new one, then press Start.",
        },
        done: {
          title: ({ name }) => `${name} is on Telegram`,
          body: ({ telegramName }) =>
            `Connected as ${telegramName}. The chat is ready: send the first message there. It also appears in your conversations here.`,
          notYou: "Not your Telegram account?",
          locale: ({ language, timezone }) =>
            `Bot messages are in ${language}; times are in ${timezone}.`,
          quiet: ({ start, end }) =>
            `Your synths may write first when something needs you: without sound from ${start} to ${end}, except in a chat where you wrote or pressed a button in the last 30 minutes.`,
          change: "Change",
          profileLater: `The name and picture could not be set yet. ${product} will try again.`,
          next: ({ nextName }) => `Next: ${nextName}`,
          close: "Done",
        },
      },
      transcriber: {
        openai: "OpenAI",
        gemini: "Google Gemini",
      },
      refusal: {
        format:
          "That is not a bot token. A token looks like 123456789:AAE… Copy it again from BotFather's last message.",
        rejected:
          "Telegram does not recognise this token. Copy the newest one from BotFather and paste it again.",
        inUseSelf: ({ other, name }) =>
          `This bot is already connected to ${other}. One bot serves one chat, so create another bot for ${name}.`,
        inUseOther:
          "Someone else at your company has already connected this bot. Create your own in BotFather.",
        agentLinked: ({ name }) => `You already have a bot for ${name}.`,
        webhook:
          "This bot is connected to another service. If you use the bot here, that service stops receiving the bot's messages.",
        unreachable: `${product} could not reach Telegram. Nothing was saved. Try again in a minute.`,
        tooManyCodes:
          "Five of your bots are waiting for Start. Press Start in those chats, then try again.",
        agentGone: ({ name }) =>
          `${name} is no longer available to you, so a bot cannot be connected.`,
        ceiling: "Your account may not connect a bot. Ask an administrator.",
        noTimezone: "Choose your time zone, then try again.",
        gone: "This bot is no longer in your list. Refresh the page.",
        failed: "That did not work. Try again.",
      },
      state: {
        notAllowed: ({ name }) =>
          `Telegram is turned off for ${name} by ${name}'s owner. The bot is kept and works again when Telegram is turned on.`,
        notAllowedConnect: ({ name }) =>
          `Telegram is turned off for ${name} by ${name}'s owner.`,
        noAccess: ({ name }) =>
          `You no longer have access to ${name}, so this bot no longer answers.`,
        paused: ({ name }) =>
          `Connected. ${name} is paused and answers again when resumed.`,
        cannotWork: ({ name }) => `Connected. ${name} cannot work right now.`,
        connectedProtected: ({ name, telegramName }) =>
          `Connected as ${telegramName}. What ${name} sends cannot be forwarded or saved.`,
        sectionPaused: "Paused",
        none: "Not connected",
        preparing: "Setting up…",
        waiting: "Waiting for you to press Start",
        expired: "The link expired",
        replaced: ({ name }) =>
          `New bot. Open the chat and press Start once. Earlier conversations with ${name} stay in ${product}.`,
        connected: ({ telegramName }) => `Connected as ${telegramName}`,
        profileStale:
          "Connected. The name or picture on Telegram is out of date.",
        held: "Paused when your access was turned off. Reconnect to use this bot again.",
        blocked: ({ name }) =>
          `You blocked this bot in Telegram, so ${name} cannot write to you. Open the chat and unblock the bot.`,
        conflict:
          "Another program is using this bot's token, so this bot is not answering. If that is not you, the token may have leaked.",
        conflictFix: {
          pasted:
            "To replace the token, send /revoke to BotFather, choose this bot, and paste the new token here.",
        },
        conflictStopped: "Checking stopped after 24 hours.",
        conflictWebhook: `This bot is connected to another service, so nothing reaches ${product}.`,
        afterConflict: {
          agent: ({ time }) =>
            `Another program began using this bot's token at ${time}. That has stopped, and the bot answers again. Deciding, accepting, allowing a blocked site, and changing or withdrawing an assignment stay paused on this bot until you press That was me or replace the token.`,
          chat: ({ time }) =>
            `Another program began using this bot's token at ${time}. That has stopped, and the bot answers again. Allowing a blocked site stays paused on this bot until you press That was me or replace the token.`,
          custom_agent: ({ time }) =>
            `Another program began using this bot's token at ${time}. That has stopped, and the bot answers again. Allowing a blocked site stays paused on this bot until you press That was me or replace the token.`,
        },
        tokenRejected:
          "Telegram no longer accepts this bot's token. That happens after /revoke or /deletebot in BotFather. Paste the new token, or remove this bot.",
        unreachable: `${product} cannot reach Telegram right now and keeps trying.`,
        limited: `Telegram is limiting this bot, so some messages arrive late. Saved messages are retried when Telegram allows them. Every answer is also in the conversation in ${product}.`,
        deliveryPending:
          "Messages are saved and waiting to be delivered. Delivery will be retried without starting new work.",
        deliveryFailed:
          "A saved message could not be delivered. Press Retry delivery under the notice in the chat. No new work starts.",
        stopped: ({ admin, provider }) =>
          `This bot stopped after an internal error. Press Try now. If the bot stops again, ask ${admin ? provider : "an administrator"} to look at this.`,
        unreadableHost: ({ provider }) =>
          `This bot's token is still stored, but it cannot be opened right now, so the bot is not answering. ${provider ? `The bot works again once ${provider} restores the setting that encrypts tokens.` : "Ask an administrator."} Removing the bot discards the token for good.`,
        unreadableKey:
          "The token saved for this bot cannot be opened with the encryption key in use here, so the bot is not answering. Paste a new token to bring the bot back.",
        agentGone: ({ name }) =>
          `${name} no longer exists, so this bot no longer answers.`,
      },
      profile: {
        nameCut: ({ shortened }) =>
          `Telegram shows names up to 64 characters; the bot is named ${shortened}.`,
      },
      token: {
        title: ({ name }) => `Paste a new token for ${name}'s bot`,
        body: "To get a new token, send /revoke to BotFather and choose this bot. A new token for the same bot changes nothing else. A token from a different bot replaces this bot after the new connection is saved: you then open the new chat and press Start once. If saving fails, your current bot is kept.",
        retryPaste:
          "That may not have gone through. Paste the same token again: nothing happens twice.",
        pasteOnceMore: "Paste the same token once more to use this bot here.",
        completedRemoved:
          "The replacement completed, and that bot was later removed. The bot list has been refreshed.",
        completedChanged:
          "This token change completed earlier. The bot has changed again since then. The current state is shown.",
        replaceFailed:
          "The replacement did not go through. Your current bot was not changed.",
        savedRetry:
          "The token was saved but this bot could not start. Choose Try now on its row.",
        same: "That is the token this bot already has, so nothing was changed. For a new token, send /revoke to BotFather, choose this bot, and paste the token from BotFather's answer here.",
      },
      confirm: {
        useHere: {
          title: "Use this bot here?",
          body: "The other service stops receiving this bot's messages.",
        },
        thatWasMe: {
          title: "Was the other program yours?",
          body: "Confirm only if you ran something else with this bot's token yourself, for example a test or another tool. If you did not, someone else may have the token: replace the token instead.",
          button: "Yes, that was me",
        },
        otherAccount: {
          title: "Connect a different Telegram account?",
          body: ({ telegramName }) =>
            `This bot stops answering ${telegramName} at once. No new reply is sent to that account, but a message already sent to Telegram may still arrive. You then get a new link to open with the Telegram account you want.`,
          button: "Disconnect and get a new link",
        },
        remove: {
          title: ({ name }) => `Remove ${name}'s Telegram bot?`,
          body: ({ name }) =>
            `The bot stops answering at once and the token is deleted from ${product}. No new reply is sent; a message already sent to Telegram may still arrive. Your conversations with ${name} stay in ${product}. The bot itself stays in your Telegram account until you delete it in BotFather with /deletebot.`,
          button: "Remove bot",
        },
        lost: {
          title: ({ count }) =>
            count === 1
              ? "Disconnect your bot?"
              : `Disconnect all ${count} bots?`,
          body: ({ count }) =>
            count === 1
              ? "The bot stops answering at once. No new reply is sent to the disconnected account; a message already sent to Telegram may still arrive. Reconnect it from this page when you are ready."
              : "The bots stop answering at once. No new reply is sent to the disconnected accounts; a message already sent to Telegram may still arrive. Reconnect each bot from this page when you are ready.",
        },
      },
      lost: {
        title: "Lost your phone?",
        body: "Disconnect every bot now. Nothing is deleted, and you reconnect each one from here.",
        button: "Disconnect all bots",
      },
      toast: {
        tokenReplaced: ({ name }) =>
          `Token replaced. ${name} keeps answering in the same chat.`,
        botReplaced: "Bot replaced. Open the chat from its row.",
        profileApplied: "Name and picture applied.",
        thatWasMe: "Confirmed. The pause on this bot has ended.",
        usedHere: "Done. This bot now answers here.",
        disconnected:
          "Disconnected. Open the chat with the Telegram account you want and press Start.",
        removed:
          "Removed. To delete the bot from Telegram, send /deletebot to BotFather.",
        lost: "All bots are disconnected.",
      },
      unavailable: {
        off: ({ admin, provider }) =>
          `Telegram is switched off for your company. Ask ${admin ? provider : "an administrator"} to switch Telegram on.`,
        offKept: ({ admin, provider }) =>
          `Telegram is switched off for your company. Your bots are kept and answer again when Telegram is switched on. Ask ${admin ? provider : "an administrator"} to switch Telegram on.`,
        notSetUp: `Telegram is not set up for your company. With it, you chat with ${product} from the Telegram app on your phone.`,
        setupAskAdmin: "Ask an administrator if you want it.",
        setupAskProvider: ({ provider }) => `Ask ${provider} to set it up.`,
        secretMissing:
          "Telegram bots cannot be added right now: the setting that encrypts their tokens is missing.",
        secretInvalid:
          "Telegram bots cannot be added right now: the setting that encrypts their tokens is not valid.",
        hostChanged: ({ provider }) =>
          provider
            ? `Telegram is paused until ${provider} confirms which server should connect to Telegram. Existing bot settings are saved.`
            : "Telegram is paused: the service moved to a new server, and the move is not confirmed yet. Existing bot settings are saved. Ask an administrator.",
        polledElsewhere:
          "Telegram is paused here because several bots conflict with another program. Your bots are kept.",
        unknown: "Telegram is not available right now.",
        askAdmin: "Ask an administrator.",
        next: ({ provider }) => `Ask ${provider} to fix this.`,
        reference: ({ code }) => `Reference for support: ${code}`,
        limitPerson: ({ count }) =>
          `You have ${count} Telegram ${count === 1 ? "bot" : "bots"}, the most one person can have here. Remove one you no longer use to add another.`,
        limitAll: ({ admin, provider }) =>
          `No more Telegram bots can be added here: the limit is reached. Remove one you no longer use, or ask ${admin ? `${provider} to raise the limit` : "an administrator"}.`,
        loadError:
          "Your Telegram bots could not be loaded. Check your connection and refresh.",
      },
      prefs: {
        title: "Messages from your bots",
        language: {
          label: "Language of bot messages",
          body: "Changing it also changes each bot's description and commands.",
        },
        timezone: {
          label: "Time zone",
          body: "Taken from this browser when you connected your first bot.",
        },
        intro:
          "These apply to all your Telegram bots. An answer to your own message always arrives.",
        notify: {
          label: "What your synths may write to you about first",
          all: "Questions, results and problems",
          questions: "Only questions that need you",
          none: "Nothing",
        },
        quiet: {
          label: "Quiet hours",
          body: ({ start, end }) =>
            `From ${start} to ${end} messages arrive without sound, except in a chat where you wrote or pressed a button in the last 30 minutes. Nothing is held back.`,
          from: "From",
          to: "To",
          same: "The two times must differ.",
        },
        summary: {
          label: "Morning summary",
          body: ({ time }) =>
            `At ${time}, each synth with something to report sends one message without sound: what was finished and what waits for you. Nothing is sent on a day with nothing to say.`,
          at: "At",
        },
        mute: "To silence one of them, mute that chat in Telegram.",
        badTime: "Use a time like 21:00.",
        inChat:
          "/settings in any bot changes the same things, except the time zone.",
        saved: "Saved.",
        failed: "That could not be saved. Try again.",
      },
      admin: {
        title: "Telegram at your company",
        counts: ({ bots, people, polling, failing, held }) =>
          `${bots} ${bots === 1 ? "bot" : "bots"} for ${people} ${people === 1 ? "person" : "people"}: ${polling} working, ${failing} need the owner's attention, ${held} paused because access was turned off.`,
        none: "Nobody has connected a Telegram bot yet.",
        limits: ({ perPerson, limit }) =>
          `One person can connect up to ${perPerson} ${perPerson === 1 ? "bot" : "bots"}; ${limit} ${limit === 1 ? "bot" : "bots"} in all.`,
        private:
          "Bots are personal. Nobody but the owner sees a bot's username, and nobody sees a token.",
        voiceOn: ({ transcriber }) =>
          `Voice notes are turned into text by ${transcriber}, one of the AI services already used here. Each person agrees in the chat before the first recording is sent, and is asked again if that service changes.`,
        voiceOff: ({ provider }) =>
          `Voice notes are not switched on here. They can be switched on by ${provider} when one of the AI models set up here comes directly from OpenAI or Google.`,
      },
      webPage: {
        work: "Assignments",
        memory: "Open Memory",
        conversations: "Open conversations",
        addSynth: "New synth",
        telegram: "Open Telegram settings",
        scheduled: "Open scheduled tasks",
        account: "Open Account",
      },
    },
  };
}

/** The dictionary for a deployment that names no product. */
export const enUS = createEnUS(DEFAULT_PRODUCT_NAME);
