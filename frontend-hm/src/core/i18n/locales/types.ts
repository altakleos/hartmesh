import type { ChatModelsTranslations } from "./chat-models-en";
import type { ChatOptionsTranslations } from "./chat-options-en";
import type { connectionsEn } from "./connections-en";
import type { interruptedReplyEn } from "./interrupted-reply";
import type { modelSummaryEn } from "./model-summary-en";

export interface StorageUnavailableTranslations {
  serverNotReady: string;
  serverCheckFailed: string;
  agentsPaused: (provider: string | null) => string;
  serverMoved: (name: string, provider: string | null) => string;
  filesUnchecked: (name: string) => string;
  agentsWait: string;
  diskTooSmall: (provider: string | null) => string;
  storageMissing: (provider: string | null) => string;
  storageUnreadable: (provider: string | null) => string;
  serverNotReadyFiles: (provider: string | null) => string;
  serverCheckFailedFiles: (provider: string | null) => string;
  next: (provider: string) => string;
  reference: (code: string) => string;
  askAdmin: string;
}

/** Who made a link: a person here, or whoever runs the product (never named). */
export type LinkMaker = { kind: string; name?: string | null };

export interface Translations {
  aiModels: typeof modelSummaryEn;
  chatModels: ChatModelsTranslations;
  chatOptions: ChatOptionsTranslations;
  connections: Omit<typeof connectionsEn, "refusals"> & {
    refusals: Record<string, string>;
  };
  people: {
    you: string;
    youInline: string;
    formerNamed: (person: string) => string;
    former: string;
    unknown: string;
  };
  chat: {
    conversationLoadFailed: string;
    earlierMessagesFailed: string;
    retryEarlierMessages: string;
    reloadConversation: string;
    filesFull: (support: string, canDelete?: boolean) => string;
    filesPreparing: (support: string) => string;
    filesNoSeat: (administrator: boolean, provider: string) => string;
    filesFault: (support: string) => string;
    filesUnavailable: string;
    myFilesUnchecked: string;
  };
  auth: { noSeats: string };
  attention: {
    newResult: string;
    unfinished: string;
    result: string;
    emptyEverything: string;
    emptyTasksHelp: string;
    navWaiting: (pending: number) => string;
    menuWaiting: (pending: number) => string;
    opened: string;
    notStarted: (day: string) => string;
    pausedThen: (day: string, name: string) => string;
    navCount: (pending: number) => string;
    shared: (name: string) => string;
    working: (name: string) => string;
    waiting: (name: string) => string;
    title: string;
    noPermission: string;
    question: string;
    reason: string;
    expected: string;
    information: string;
    decision: string;
    create: string;
    purpose: string;
    choices: string;
    reset: string;
    retry: string;
    unconfirmed: string;
    requestLink: string;
    pending: string;
    answered: string;
    all: string;
    review: string;
    empty: string;
    emptyPending: string;
    emptyHelp: string;
    answeredHelp: string;
    emptyAnswered: string;
    allHelp: string;
    ownerless: string;
    notResumed: string;
    checked: string;
    decided: string;
    accepted: string;
    replaced: string;
    rejected: string;
    withdrawn: string;
    choose: string;
    go: string;
    loading: string;
    older: string;
    tryAgain: string;
    loadError: string;
    unavailableStill: string;
    closedChecked: string;
    closedDecided: string;
    closedReplaced: string;
    closedWithdrawn: string;
  };
  assignmentCard: {
    title: (name: string) => string;
    audience: (name: string) => string;
    audiencePrivate: string;
    deadline: string;
    note: (name: string) => string;
  };
  agentWork: {
    execution: (name: string) => string;
    openConversation: string;
    reportedComplete: (name: string) => string;
    due: string;
    inputNotice: (name: string) => string;
    stop: string;
    stopConfirm: (name: string) => string;
    stopNow: string;
    keepWorking: string;
    stopPending: (name: string) => string;
    stopped: (person: string, time: string) => string;
    stoppedByEdit: (person: string) => string;
    stoppedByWithdraw: (person: string) => string;
    stoppedByService: (name: string) => string;
    stoppedPlain: string;
    stopNothing: (name: string) => string;
    stopFailed: string;
    uncertain: (name: string) => string;
    uncertainWaiting: (name: string) => string;
    attemptFailed: (name: string, support: string) => string;
    endedWithoutReport: (name: string, mayEdit: boolean) => string;
    /** For somebody who can neither edit nor resume it; no `owner` where nobody can. */
    endedWithoutReportReader: (name: string, owner: string | null) => string;
    recoverActivation: string;
    recoverActivationNote: string;
    cancel: string;
    reconcileNeeded: (name: string, owner: string) => string;
    reconcileNeededOwnerless: (name: string) => string;
    reconcile_mandate: string;
    sharedNotice: (name: string) => string;
    advanced: string;
    reconcileAttempt: string;
    containmentReceipt: (name: string) => string;
    containmentNotice: (name: string) => string;
    latest: string;
    manualFirst: (name: string) => string;
    unresolvedAsk: (owner: string) => string;
    unresolvedAskOwnerless: (name: string) => string;
    host: string;
    attemptStatus: {
      starting: string;
      running: string;
      stopping: string;
      uncertain: string;
      succeeded: string;
      failed: string;
      cancelled: string;
      contained: string;
      notStarted: string;
      noResult: string;
    };
    attempt: {
      busy: (name: string, action: string) => string;
      runLimit: (name: string, action: string) => string;
      restarting: (name: string, action: string) => string;
      startingElsewhere: (name: string, action: string) => string;
      startFailed: (name: string, action: string, support: string) => string;
      stepLimit: (name: string, action: string, mayEdit: boolean) => string;
    };
    workLimit: {
      one: string;
      many: (count: number) => string;
      which: (
        agent: string,
        objective: string,
        time: string,
        person: string,
      ) => string;
      starting: (agent: string) => string;
      free: (name: string) => string;
    };
    event: {
      delegate: string;
      activate: string;
      progress: string;
      outcome: string;
      request_input: string;
      revise_input: string;
      assess_input: string;
      suggest: string;
      derive: string;
      derived: string;
      human_response: string;
      request_route: string;
      request_withdraw: string;
      input: string;
      decide: string;
      accept: string;
      edit: string;
      cancel: string;
      reopen: string;
      changes_requested: string;
      reconcile_mandate: string;
      reconcile_attempt: string;
      stop: string;
      attempt_settled: string;
      attempt_uncertain: string;
      attempt_contained: string;
      other: string;
    };
    contained: {
      containerAbsent: (name: string) => string;
      runOrphaned: (name: string) => string;
      runNeverStarted: (name: string) => string;
      startFailed: (name: string, support: string) => string;
      outcomeUncertain: (name: string) => string;
      idle: (name: string) => string;
      lifecycle: (name: string) => string;
      storageRecovery: (name: string) => string;
      operator: (name: string, provider: string | null) => string;
      hostReplaced: (name: string) => string;
      unknown: (name: string) => string;
      kept: string;
      candidate: string;
    };
  } & Record<
    | "accept"
    | "acceptUnchecked"
    | "acceptedBy"
    | "activate"
    | "addSource"
    | "blocked"
    | "cancelEdit"
    | "cancelled"
    | "candidate"
    | "changes_requested"
    | "completed"
    | "creator"
    | "criteria"
    | "currentWork"
    | "decide"
    | "delegate"
    | "delegateSuggestion"
    | "edit"
    | "empty"
    | "high"
    | "history"
    | "input"
    | "lastActivity"
    | "low"
    | "needsInput"
    | "next"
    | "nextAction"
    | "normal"
    | "note"
    | "objective"
    | "open"
    | "path"
    | "previous"
    | "priority"
    | "progress"
    | "recentOutcomes"
    | "refresh"
    | "removeSource"
    | "reopen"
    | "replaceUnavailable"
    | "resetResponse"
    | "responsibilities"
    | "responsibility"
    | "resume"
    | "retry"
    | "reviewRequired"
    | "save"
    | "sources"
    | "space"
    | "submitted"
    | "suggestion"
    | "title"
    | "unavailableSource"
    | "unchecked"
    | "unconfirmed"
    | "urgent",
    string
  >;
  sandboxNetwork: {
    title: string;
    blocked: (
      name: string,
      host: string,
      minutes: number,
      provider: string | null,
    ) => string;
    neverAllowed: string;
    allow: (minutes: number) => string;
    keepBlocked: string;
    allowed: (host: string, minutes: number, name: string) => string;
    kept: (host: string) => string;
    managersOnly: (name: string) => string;
    deniedAsk: (
      name: string,
      host: string,
      owner: string,
      support: string | null,
    ) => string;
    deniedAskOwnerless: (
      name: string,
      host: string,
      support: string | null,
    ) => string;
    denied: (name: string, host: string, provider: string | null) => string;
  };
  agentInstances: Record<
    | "administratorSupport"
    | "name"
    | "start"
    | "home"
    | "rename"
    | "delete"
    | "retry"
    | "abandon"
    | "abandoned"
    | "unconfirmed"
    | "refresh"
    | "loading"
    | "more"
    | "fact"
    | "addFact"
    | "removeFact"
    | "clearMemory"
    | "exportMemory"
    | "importMemory"
    | "replaceMemory"
    | "operationError",
    string
  > & {
    connections: {
      heading: string;
      intro: (name: string) => string;
      off: string;
      empty: string;
      loadFailed: string;
      writeFailed: string;
      giveTitle: (name: string, connection: string) => string;
      giveScope: (name: string) => string;
      giveData: (name: string) => string;
      giveAccount: string;
      brief: (name: string) => string;
      members: (count: number, name: string) => string;
      give: string;
      changed: string;
      givenBy: (person: string, date: string) => string;
      givenOn: (date: string) => string;
      unsupported: string;
      active: (name: string, names: string) => string;
      disclosure: (name: string) => string;
      packageOrigin: (source: string, person: string) => string;
      credentialReserved: string;
      reasons: Record<
        | "switched-off"
        | "not-remote"
        | "per-person-credentials"
        | "per-request-credentials"
        | "agent-credential"
        | "long-running"
        | "ambiguous",
        string
      > &
        Record<
          "needs-reconnect" | "no-longer-offered",
          (name: string) => string
        >;
    };
    welcome: {
      title: (name: string) => string;
      body: string;
      bodyMemoryOff: string;
      onlyYouOwn: string;
      shareLater: string;
      sharedBy: (owner: string) => string;
      sharedHere: (count: number) => string;
      addHereHelp: string;
      prefilled: string;
      firstMessage: (name: string) => string;
      tipFiles: (name: string) => string;
      tipWork: string;
    };
    chat: { alsoWorking: string };
    busy: (name: string) => string;
    conversationLimit: (name: string) => string;
    restarting: (name: string) => string;
    startingElsewhere: (name: string) => string;
    interruptedByManager: (name: string) => string;
    commandOutcomeUnknown: (name: string) => string;
    interruptedByRecovery: (name: string) => string;
    interrupted: (name: string) => string;
    interruptedByService: string;
    create: {
      nameInvalid: string;
      roleBlank: string;
      roleBlankDescription: string;
      rolesFailed: string;
      replaceBrief: string;
      keepBrief: string;
      useRoleBrief: string;
      briefPlaceholder: string;
      briefTooLong: string;
      slow: string;
      briefFailed: string;
    };
    files: {
      recovery: {
        reader: (name: string, owner: string) => string;
        readerOwnerless: (name: string) => string;
        readerOwner: (name: string) => string;
        otherConversation: string;
        otherTask: string;
        pending: (name: string) => string;
        save: (path: string) => string;
        folder: (path: string) => string;
        remove: (path: string) => string;
        copy: (path: string) => string;
        accept: string;
        /** `closed`: of a task that the reader cannot open. */
        confirm: (name: string, closed?: boolean) => string;
        acknowledge: string;
        settled: string;
        unknown: string;
      };
      drop: (name: string) => string;
      choose: string;
      newFolder: string;
      folderName: string;
      newName: string;
      move: string;
      moveTo: string;
      deleteConfirm: (file: string) => string;
      uploading: (percent: number) => string;
      saved: (name: string) => string;
      savedAs: (file: string) => string;
      refused: (file: string) => string;
      noAccess: (name: string) => string;
      tooLarge: (file: string, max: string) => string;
      listFailed: (name: string) => string;
      listLive: (name: string) => string;
      invalidName: string;
      reserved: (name: string) => string;
      nameTaken: string;
      fileChanged: string;
      folderNotEmpty: string;
      notFound: string;
      actionFailed: string;
      checkAgain: string;
      checkingChange: (file: string) => string;
      pendingChange: string;
      missingChange: string;
      unavailableCheck: string;
      deniedCheck: string;
      unconfirmedChange: string;
      unconfirmedUpload: (file: string, name: string) => string;
      completedChange: string;
    };
    memory: (name: string) => string;
    memoryNotice: (name: string) => string;
    confirmMemory: (name: string) => string;
    memoryUnavailable: (name: string) => string;
    memoryTooLarge: string;
    memoryInvalid: string;
    providerFallback: string;
    filesBusy: (name: string) => string;
    group: { unfinished: string };
    unfinished: (name: string) => string;
    finishSetup: string;
    remove: string;
    unfinishedElsewhere: (name: string) => string;
    unfinishedCompleted: (name: string) => string;
    marker: { ai: string };
    conversations: {
      with: (person: string) => string;
      untitled: string;
      running: string;
      loadFailed: string;
    };
    access: {
      add: string;
      searchHint: string;
      searchHintName: string;
      noNameMatch: string;
      noResults: string;
      searchHintFull: string;
      find: string;
      notFoundFull: string;
      searchFailed: string;
    };
    interrupt: {
      title: (name: string) => string;
      body: (change: string, name: string, list: string) => string;
      bodyUnknown: (change: string, name: string) => string;
      adopt: string;
      memory: string;
      work: (objective: string) => string;
      wait: (name: string) => string;
      now: string;
      pending: (name: string) => string;
    };
    lifecycleAction: {
      suspend: string;
      restore: string;
      delete: string;
      adopt: string;
    };
    unavailable: StorageUnavailableTranslations;
    state: {
      working: string;
      idle: string;
      lastActive: (time: string) => string;
      neverUsed: string;
      paused: string;
      unfinished: string;
      unavailable: string;
      changing: string;
    };
    notFound: string;
    backToList: string;
    tabs: {
      conversations: string;
      files: string;
      work: string;
      settings: string;
    };
    pending: (name: string) => string;
    settings: {
      renamed: string;
      briefNote: (name: string) => string;
      briefApplied: string;
      runningNow: (name: string) => string;
      deleteUnverified: (name: string, provider: string | null) => string;
      deleting: (name: string) => string;
      abandonConfirm: (name: string) => string;
      abandonRefused: string;
    };
  };
  /** Each `Ownerless` key is the form for a synth that has no owner. */
  synths: {
    privateNotice: (name: string) => string;
    memoryNotice: (name: string, owner: string) => string;
    memoryNoticeForOwner: (name: string) => string;
    memoryNoticeOwnerless: (name: string) => string;
    memoryOff: (name: string) => string;
    memoryOffForOwner: (name: string) => string;
    memoryOffOwnerless: (name: string) => string;
    avatar: { label: string };
    sharing: { private: string; shared: string };
    /** What a synth is, where creating one begins with what it should do. */
    begin: { introduction: string; inList: string };
    firstOffer: {
      question: string;
      description: string;
      create: string;
      dismiss: string;
    };
    list: {
      title: string;
      description: string;
      new: string;
      mine: string;
      shared: string;
      allowance: (mine: number, perUser: number) => string;
      overAllowance: (mine: number, perUser: number) => string;
      limitUnfinished: (name: string) => string;
      mineEmpty: string;
      sharedEmpty: string;
      failed: string;
      retry: string;
      loading: string;
      support: string;
      unavailableHelp: (provider: string) => string;
      askAdministrator: string;
      noStorageMember: string;
      paused: string;
      pausedHelp: (provider: string) => string;
      pausedHelpMember: string;
      deleted: (name: string) => string;
      filesClearing: string;
      companyLink: (
        inUse: number,
        allowed: number,
        ownerless: number,
      ) => string;
      companyOpen: string;
    };
    card: {
      sharedWith: (count: number) => string;
      owner: (owner: string) => string;
      noOwner: string;
      sharedBy: (person: string, date: string) => string;
      handedBy: (person: string, date: string) => string;
      assignedBy: (person: string, date: string) => string;
      assignedByProvider: (provider: string, date: string) => string;
      assignedWithoutActor: (date: string) => string;
      new: string;
      paused: string;
      working: string;
    };
    select: {
      count: (count: number) => string;
      share: string;
      start: string;
      title: string;
      description: string;
      privateCard: string;
      none: string;
      cancel: string;
      tooMany: string;
    };
    share: {
      titleOne: (name: string) => string;
      titleMany: (count: number) => string;
      add: string;
      remove: string;
      onSome: (count: number, total: number) => string;
      alreadyShared: string;
      chosen: string;
      chooseOne: string;
      chooseMany: string;
      shareOnePerson: string;
      sharePeople: (count: number) => string;
      takeOff: (person: string) => string;
      givesOne: (name: string) => string;
      /** Both also say what the synth may repeat. They take the place of `givesOne` and `gives`. */
      peopleGetOne: (remembers: boolean, onlyOpenTasks?: boolean) => string;
      peopleGet: (remember: boolean, onlyOpenTasks?: boolean) => string;
      failedOne: (name: string) => string;
      failedMany: string;
      sharedTitle: string;
      changedTitle: string;
      sharedCount: (name: string, count: number) => string;
      tooManyPeople: string;
      gives: string;
      removes: string;
      apply: string;
      done: string;
      result: {
        added: string;
        alreadyShared: string;
        removed: string;
        notShared: string;
      };
    };
    create: {
      name: string;
      namePlaceholder: string;
      nameHelp: string;
      brief: string;
      introduction: string;
      briefOptional: string;
      briefPurpose: string;
      briefHelp: string;
      examples: string;
      exampleNamed: (name: string) => string;
      examplesHelp: string;
      replaceHelp: string;
      nameRequired: string;
      sharingRequired: string;
      leaveTitle: string;
      leaveHelp: string;
      keepEditing: string;
      leave: string;
      refused: (name: string) => string;
      kept: string;
      sharing: {
        label: string;
        private: { label: string; help: string };
        shared: { label: string; help: string };
        permanent: string;
      };
      briefSuggestion: string;
      briefSuggestionHelp: string;
      filesNote: string;
      submit: string;
      progress: (name: string) => string;
      lost: (name: string) => string;
      failed: (name: string) => string;
      noConversation: (name: string) => string;
    };
    page: {
      makeCopy: string;
      youOwn: string;
      pausedTitle: (name: string) => string;
      pausedOwnerHelp: string;
      pausedReaderHelp: (owner: string) => string;
      resumed: (name: string) => string;
      created: (name: string) => string;
      createdHelp: string;
      pausedNotice: (name: string) => string;
      pausedNoticeOther: (name: string, owner: string) => string;
      pausedNoticeOtherOwnerless: (name: string) => string;
    };
    header: {
      handedOver: (
        actor: string,
        name: string,
        owner: string,
        date: string,
      ) => string;
      ownerSet: (actor: string, owner: string, date: string) => string;
      ownerSetSelf: (owner: string, date: string) => string;
      ownerSetWithoutActor: (owner: string, date: string) => string;
      handedOverWithoutActor: (
        name: string,
        owner: string,
        date: string,
      ) => string;
    };
    conversations: {
      note: string;
      people: (person: string | null, others: number) => string;
      empty: (name: string) => string;
    };
    settings: {
      memorySwitch: (name: string) => string;
      memorySwitchHelp: (name: string) => string;
      saveBrief: string;
      briefKeepHelp: (name: string) => string;
    };
    private: { note: string };
    pause: {
      button: string;
      title: (name: string) => string;
      resume: string;
    };
    people: {
      heading: string;
      ownerTag: string;
      readOnly: (owner: string, name: string) => string;
      readOnlyOwnerless: (name: string) => string;
      remove: string;
      removeTitle: (person: string, name: string) => string;
      panelTitle: string;
      started: string;
      addedBy: (person: string, date: string) => string;
      since: (date: string) => string;
      add: string;
      addHint: (name: string) => string;
      addNone: (name: string) => string;
      nobodyCanUse: (name: string) => string;
      shareFirst: (name: string) => string;
      shareThis: string;
      shareSomeoneElse: string;
      onlyOwnerCanShare: (owner: string, name: string) => string;
      ownerlessCannotShare: (name: string) => string;
      back: string;
      addTitle: string;
      addWarning: (person: string) => string;
      cannotUndo: string;
      cannotUndoHelp: string;
      addSubmit: string;
      addFailed: (person: string) => string;
      cannotAdd: (person: string) => string;
      addRetry: string;
      backToList: string;
      added: (person: string) => string;
      addedHelp: string;
      addOneHere: string;
      telegramOnly: (name: string) => string;
    };
    ownerless: {
      title: (name: string, date: string) => string;
      detail: string;
    };
    handOver: {
      button: string;
      title: (name: string) => string;
      choose: (name: string) => string;
      getsBeforeUpgrade: (person: string) => string;
      done: (name: string, person: string) => string;
    };
    conversation: {
      added: (adder: string, person: string) => string;
      paused: (name: string) => string;
      pausedWithoutOwner: (name: string) => string;
      pausedOwnerHelp: string;
      pausedReaderHelp: (owner: string) => string;
      pausedWithoutOwnerHelp: string;
      removeFromList: string;
      removeTitle: string;
      removeBody: string;
      removeBodyLast: string;
      removeBusy: string;
      privacy: (name: string) => string;
      hearLater: (name: string) => string;
      hearOne: (person: string, name: string, first: string) => string;
      hearSome: (people: string[], name: string) => string;
      hearMany: (count: number, name: string) => string;
      hearAll: (name: string) => string;
      privacyMemoryOff: (name: string) => string;
      unavailable: string;
      assignment: string;
      usedCompany: (connection: string) => string;
    };
    files: {
      conversationTitle: string;
      conversationNote: (name: string) => string;
      conversationEmpty: (name: string) => string;
      saveToLibrary: string;
      libraryUnavailable: (file: string) => string;
      saveTitle: (file: string, name: string) => string;
      saveBody: (name: string) => string;
      saved: (file: string) => string;
      savedBySynth: (name: string, file: string) => string;
      deleteTitle: (file: string) => string;
      deleteBody: string;
      copyToMyFiles: string;
      beforeUpgrade: string;
      beforeUpgradeNote: (name: string) => string;
      beforeUpgradeNotePrivate: (name: string) => string;
      beforeUpgradeDeleteBody: string;
    };
    library: {
      device: string;
      switch: string;
      myConversations: string;
      note: (name: string) => string;
      readerNote: (name: string, person: string) => string;
      privateNote: string;
      add: string;
      addTitle: string;
      upload: string;
      uploadHint: string;
      folderHint: (name: string) => string;
      empty: string;
      addHint: (name: string) => string;
      readerEmpty: (person: string) => string;
      by: (person: string) => string;
      made: (name: string) => string;
      madeAudience: (name: string, day: string) => string;
      audience: (name: string, person: string, day: string) => string;
      copyToConversation: string;
      rename: string;
      move: string;
      remove: string;
      edit: string;
      editing: string;
      text: (name: string) => string;
      conflict: string;
      saveCopy: string;
      discard: string;
      saved: (name: string) => string;
      savedCopy: (copy: string, name: string) => string;
      leave: string;
      unsaved: string;
      keep: string;
      deleteTitle: string;
      deleteLibrary: (name: string) => string;
      deletePrivate: string;
      conversationsNote: (name: string) => string;
      conversationNote: string;
      conversationFile: string;
      people: string;
      nothing: string;
      saveLibrary: string;
      deleteConversation: string;
      copied: (name: string) => string;
      failed: (name: string) => string;
    };
    work: {
      privateAttempt: string;
      sourceBeforeUpgrade: (owner: string) => string;
      sourceBeforeUpgradeOwnerless: (name: string) => string;
    };
    connections: {
      companyReadOnly: (name: string, owner: string, names: string) => string;
      companyReadOnlyOwnerless: (name: string, names: string) => string;
      companyNone: (name: string) => string;
      callRefused: {
        busy: (connection: string) => string;
        noLongerOffered: (connection: string) => string;
        toolNotOffered: (connection: string) => string;
        changed: (connection: string) => string;
        notSwitchedOn: (connection: string, name: string) => string;
        token: (connection: string) => string;
        address: (connection: string) => string;
        notConnection: (connection: string) => string;
        other: (connection: string, name: string) => string;
      };
    };
    memory: {
      profileTitle: string;
      profileNote: (name: string) => string;
      profileRemove: string;
      profileRemoveBody: (name: string) => string;
      off: (name: string) => string;
    };
    company: {
      title: string;
      total: (inUse: number, allowed: number) => string;
      over: (inUse: number, allowed: number) => string;
      providerOnly: string;
      perPerson: string;
      person: string;
      owned: string;
      perPersonNote: string;
      accountOff: string;
      accountOffNote: (provider: string | null) => string;
      ownerless: string;
      ownerlessNote: string;
      sharedWithNobody: string;
      previous: (person: string) => string;
      since: (date: string) => string;
      reasonOff: string;
      reasonLeft: string;
      none: string;
      assign: string;
      assignTitle: (count: number) => string;
      assignGets: string;
      assignPreviousKeeps: string;
      sharedTitle: string;
      sharedNone: string;
      changeOwner: string;
      changeTitle: (count: number) => string;
      changeBody: (person: string) => string;
      assigned: (name: string, person: string) => string;
    };
    refusals: {
      unavailable: string;
      "not-owner": (name: string, owner: string) => string;
      ownerless: (name: string) => string;
      "not-administrator": string;
      "person-unavailable": (person: string) => string;
      "no-access": {
        owner: (person: string, name: string) => string;
        participant: (person: string, name: string, owner: string) => string;
        participantOwnerless: (person: string, name: string) => string;
      };
      "is-owner": (person: string, name: string) => string;
      "synth-private": string;
      "lifecycle-pending": {
        owner: (name: string) => string;
        administrator: (name: string) => string;
      };
      "synth-limit": {
        owner: (allowed: number) => string;
        notOwner: (allowed: number) => string;
        administrator: (provider: string) => string;
      };
      "synth-owner-limit": {
        self: (mine: number, perUser: number) => string;
        person: (person: string, perUser: number) => string;
      };
      "synth-none-free": (provider: string | null) => string;
      "synth-paused": (name: string, owner: string) => string;
      "synth-pausedOwnerless": (name: string) => string;
      "agent-not-active": (name: string, owner: string) => string;
      "agent-not-activeOwnerless": (name: string) => string;
      "not-your-message": string;
      "not-participant": string;
      "already-participant": (person: string) => string;
      "telegram-conversation": string;
      "assignment-conversation": string;
      "not-alone": string;
      /** By how the task's newer piece stands. */
      "newer-piece": {
        result: string;
        done: string;
        working: string;
        question: string;
        resume: string;
        stopped: string;
        unfinished: string;
        made: string;
      };
      "piece-working": string;
      "piece-waits": string;
      "task-withdrawn": string;
      "not-in-folder": (file: string) => string;
      "files-full": {
        owner: (name: string) => string;
        participant: (name: string, owner: string) => string;
        participantOwnerless: (name: string) => string;
      };
      "source-not-shared": (name: string, file: string) => string;
      "same-owner": (person: string, name: string) => string;
      "not-yours": string;
      "not-between-agents": string;
      "not-available": string;
    };
  };
  storageSpaces: {
    membersHint: string;
    openSynths: string;
    createOff: string;
    confirmAction: string;
    recovery: string;
    recoveryNotice: string;
    backup: string;
    archive: string;
    deleteSpace: string;
    restore: string;
    consistentBackup: string;
    attachedEnvironments: string;
    retireEnvironments: string;
    providerUnavailable: string;
    pendingOperation: string;
    acceptCurrentState: string;
    restoreNotice: string;
    deleteNotice: string;
    acceptStateNotice: string;
    confirmLifecycle: string;
    recoveryPending: string;
    title: string;
    description: string;
    unavailable: string;
    unavailableHint: string;
    newSpace: string;
    spaceName: string;
    custody: string;
    personal: string;
    company: string;
    noSpaces: string;
    openRoot: string;
    path: string;
    newFolder: string;
    newFile: string;
    upload: string;
    loadError: string;
    operationError: string;
    truncated: string;
    readOnly: string;
    editorNotice: string;
    confirmRemove: string;
    removeHint: string;
    newName: string;
    textContent: string;
    quota: string;
    copy: string;
    copySource: string;
    sourcePath: string;
    destinationPath: string;
    disclosure: string;
    disclosureLabel: string;
    limitText: string;
    unsupportedEntry: string;
    accessLabel: string;
    utf8Notice: string;
    back: string;
    empty: string;
    reload: string;
    noEditor: string;
  };
  extensions: {
    fileDestinationsUnavailable: string;
    navigation: string;
    pageLoading: string;
    pageUnavailable: string;
    pageUnavailableHint: string;
    reload: string;
    viewFailed: string;
    actionFailed: string;
  };
  // Locale meta
  locale: {
    localName: string;
  };

  // Common
  common: {
    scrollToBottom: string;
    home: string;
    settings: string;
    delete: string;
    edit: string;
    rename: string;
    renameFailed: string;
    share: string;
    openInNewWindow: string;
    close: string;
    dialogContents: string;
    conversation: string;
    dismiss: string;
    more: string;
    search: string;
    loadMore: string;
    download: string;
    thinking: string;
    artifacts: string;
    public: string;
    custom: string;
    notAvailableInDemoMode: string;
    loading: string;
    version: string;
    lastUpdated: string;
    code: string;
    preview: string;
    cancel: string;
    save: string;
    install: string;
    create: string;
    import: string;
    export: string;
    exportAsMarkdown: string;
    exportAsJSON: string;
    exportSuccess: string;
    exportFailed: string;
    editAndRerun: string;
    updateAndRerun: string;
    editRerunWarning: string;
    branch: string;
    showArtifacts: string;
    browser: string;
    showBrowser: string;
  };

  runProgress: {
    residentPreparing: (name: string) => string;
    residentStarting: (name: string) => string;
    residentStartingLong: (name: string) => string;
    residentStartFailed: (name: string, support: string) => string;
    preparing: string;
    workspaceStarting: string;
    thinking: string;
  };

  runDuration: {
    reasoning: string;
    working: string;
    completedIn: (duration: string) => string;
    description: string;
    lessThanSecond: string;
    hours: (value: number) => string;
    minutes: (value: number) => string;
    seconds: (value: number) => string;
    separator: string;
  };

  home: {
    docs: string;
    blog: string;
  };

  // Welcome
  welcome: {
    createYourOwnSkill: string;
    createYourOwnSkillDescription: string;
  };

  // Clipboard
  clipboard: {
    copyToClipboard: string;
    copiedToClipboard: string;
    failedToCopyToClipboard: string;
    linkCopied: string;
  };

  artifactSelection: {
    rewrite: string;
    instructions: string;
    exactRequired: string;
    review: string;
    original: string;
    replacement: string;
    apply: string;
    applied: string;
    changed: string;
    limit: string;
  };

  artifactEditing: {
    unsaved: string;
    saving: string;
    saved: string;
    exit: string;
    discard: string;
    discardChanges: string;
    conflict: string;
    conflictShort: string;
    runInProgress: string;
    saveFailed: string;
  };

  returnedFile: {
    preview: string;
    back: string;
    contents: string;
    more: string;
    selectFile: string;
    shared: string;
    sharedDetail: string;
    shareDetail: string;
    shareDetailWithoutUndo: string;
    stopSharing: string;
    copyText: string;
    saved: string;
    savedNotice: string;
    fileKind: (kind: string) => string;
    document: string;
    spreadsheet: (kind: string) => string;
    slides: string;
    unshowableSpreadsheet: string;
    downloadSpreadsheet: string;
    unshowableDocument: string;
    downloadDocument: string;
    unshowableSlides: string;
    downloadSlides: string;
    unshowableFile: string;
    downloadFile: string;
    writeDropped: string;
    writeDroppedDetail: string;
  };
  artifactPreview: {
    limited: (previewSize: string, totalSize?: string) => string;
    loadFullFile: string;
    loadingFullFile: string;
    retry: string;
    busy: string;
    previewFailed: string;
    viewSource: string;
    missingTarget: string;
  };

  report: {
    draftKind: (number: number, kinds: string) => string;
    openDraftReport: (title: string, number: number, kinds: string) => string;
    earlierDrafts: string;
    draft: (number: number) => string;
    earlierDraft: (number: number) => string;
    earlierCopy: (number: number) => string;
    draftFurtherDown: (number: number) => string;
    copyFurtherDown: string;
    openEarlierDraft: (number: number, title: string) => string;
    openEarlierCopy: (number: number, title: string) => string;
    earlierDraftIntro: (number: number) => string;
    newestDraftSentence: (number: number) => string;
    earlierDraftSheet: (number: number, newest: number) => string;
    earlierCopyIntro: string;
    earlierCopyDetail: string;
    earlierCopySheet: string;
    openNewestDraft: (number: number) => string;
    openLaterCopy: string;
    earlierShared: (number: number) => string;
    earlierSharedIntro: (number: number) => string;
    earlierSharedDetail: string;
    shareThisDraft: string;
    stopSharingDraft: (number: number) => string;
    withheld: string;
    withheldKind: string;
    checkWithheld: string;
    fileActions: string;
    tryAgain: string;
    kind: string;
    shortWord: string;
    shortExcel: string;
    kindSeparator: string;
    kindLine: (kinds: string) => string;
    fromReply: string;
    open: (title: string, kinds: string) => string;
    pane: (title: string) => string;
    chooseDownload: (title: string) => string;
    loading: string;
    unreadable: string;
    savedKinds: (kinds: string) => string;
    sharedKinds: (kinds: string) => string;
    sections: string;
    top: string;
    shareChoose: string;
    shareHint: string;
    stopSharing: string;
    sharedDetail: (kinds: string) => string;
    archive: (count: number) => string;
    archiveHint: string;
    downloading: (file: string) => string;
    downloadingAll: (count: number) => string;
    downloadFailed: (file: string) => string;
    checking: string;
    notChecked: string;
    uncertain: string;
    checkAgain: string;
    noFiles: string;
    wordKind: string;
    excelKind: string;
    saveHint: (folder?: string) => string;
    saveCount: (count: number) => string;
    shareCount: (count: number) => string;
    tickOne: string;
    alreadySaved: string;
    saving: string;
    sharing: string;
    saved: (files: string, folder?: string) => string;
    partiallySaved: (saved: number, total: number, files: string) => string;
    shareConfirmation: string;
    shareFolder: (folder?: string) => string;
    sharedNotice: (files: string) => string;
    workingFiles: (count: number) => string;
    workingHint: string;
    dataFile: string;
  };
  artifactViews: {
    noticeTone: Record<"neutral" | "positive" | "warning" | "negative", string>;
    unsupported: string;
    imageUnavailable: string;
    table: string;
    exports: string;
    exportsHint: string;
    checkingFiles: string;
    filesUncertain: string;
    noAvailableFiles: string;
    retry: string;
    collection: (name: string) => string;
    ignoredCollection: string;
  };

  artifactArchive: {
    downloadCurrent: (count: number) => string;
    currentVersionNotice: string;
    downloadFailed: string;
  };

  // Citations
  citations: {
    sourcesSummary: (count: number) => string;
    citeCount: (count: number) => string;
    copyReference: (title: string) => string;
    copiedReference: (title: string) => string;
  };

  // Workspace Changes
  workspaceChanges: {
    title: string;
    editedTitle: (count: number) => string;
    badge: (count: number, additions: number, deletions: number) => string;
    viewChanges: string;
    created: string;
    modified: string;
    deleted: string;
    openFile: string;
    loading: string;
    noChanges: string;
    diffUnavailable: string;
    binaryUnavailable: string;
    largeUnavailable: string;
    sensitiveUnavailable: string;
    truncatedUnavailable: string;
    symlinkUnavailable: string;
    truncatedSummary: string;
  };

  // Files a run produced but never presented
  artifactDelivery: {
    verificationTitle: string;
    verificationDescription: string;
    title: (count: number) => string;
    description: (count: number) => string;
    shownOfTotal: (shown: number, total: number) => string;
    receiptToast: string;
  };

  // Input Box
  inputBox: {
    conversationReference: {
      label: (title: string) => string;
      remove: (title: string) => string;
      imported: (filename: string, title: string, size: string) => string;
      untitled: string;
    };
    conversationFile: {
      mine: string;
      mineHint: string;
      mineBack: (name: string) => string;
      mineEmpty: string;
      menu: string;
      device: string;
      sources: string;
      browseAgents: string;
      backToAgents: string;
      noAgents: string;
      noSources: string;
      noFiles: string;
      unavailable: string;
      loadFailed: string;
      retry: string;
      previous: string;
      give: string;
      copying: string;
      failed: string;
      unconfirmedOwn: string;
      uncertain: string;
      check: string;
      refused: string;
      tooLarge: string;
      from: (title: string) => string;
      giveTitle: (name: string) => string;
      disclosure: (file: string, people: string) => string;
      disclosureAlone: (file: string) => string;
      changed: (time: string) => string;
    };
    agentFile: {
      attach: (name: string) => string;
      hint: (name: string) => string;
      sendWaits: string;
      uploading: (percent: number) => string;
      saved: string;
      savedAs: (file: string) => string;
      refused: (file: string) => string;
      noAccess: (name: string) => string;
      tooLarge: (file: string, max: string) => string;
    };
    placeholder: string;
    createSkillPrompt: string;
    addAttachments: string;
    inputPolish: string;
    inputPolishing: string;
    inputPolishNoChanges: string;
    inputPolishFailed: string;
    inputPolishUndo: string;
    inputPolishCancel: string;
    voiceRecordingStart: string;
    voiceRecordingUnsupported: string;
    voiceRecordingListening: string;
    voiceInputStarting: string;
    voiceInputFinishing: string;
    voiceInputCancel: string;
    voiceInputTooLarge: string;
    voiceInputUnavailable: string;
    voiceInputStartLabel: string;
    voiceInputStopLabel: string;
    voiceInputStart: string;
    voiceInputStop: string;
    voiceInputListening: string;
    voiceInputUnsupported: string;
    voiceInputPermissionDenied: string;
    voiceInputMicrophoneUnavailable: string;
    voiceInputUnsupportedLanguage: string;
    voiceInputNetworkError: string;
    voiceInputNoSpeech: string;
    voiceInputFailed: string;
    mode: string;
    flashMode: string;
    flashModeDescription: string;
    reasoningMode: string;
    reasoningModeDescription: string;
    proMode: string;
    proModeDescription: string;
    ultraMode: string;
    ultraModeDescription: string;
    reasoningEffort: string;
    reasoningEffortMinimal: string;
    reasoningEffortMinimalDescription: string;
    reasoningEffortLow: string;
    reasoningEffortLowDescription: string;
    reasoningEffortMedium: string;
    reasoningEffortMediumDescription: string;
    reasoningEffortHigh: string;
    reasoningEffortHighDescription: string;
    modelsLoading: string;
    modelsUnavailable: string;
    modelsLoadFailed: string;
    modelsRetry: string;
    searchModels: string;
    followupLoading: string;
    followupConfirmTitle: string;
    followupConfirmDescription: string;
    followupConfirmAppend: string;
    followupConfirmReplace: string;
    suggestionPlaceholderRequired: string;
    goalCommandDescription: string;
    compactCommandDescription: string;
    goalLabel: string;
    goalContinuing: string;
    goalContinuationTooltip: string;
    goalSet: string;
    goalCleared: string;
    goalNone: string;
    goalActive: string;
    goalFailed: string;
    goalTooLong: string;
    goalLengthCounter: string;
    compactSuccess: string;
    compactSkipped: string;
    compactFailed: string;
    pleaseWaitStreaming: string;
    runInputMode: string;
    queueMode: string;
    steerMode: string;
    queueModeHelp: string;
    steerModeHelp: string;
    runInputSend: string;
    runInputSteerTextOnly: string;
    runInputUnsupported: string;
    runInputFilesNotReady: string;
    runInputFilesQueued: string;
    runInputFilesTooLarge: string;
    runInputFilesFull: string;
    runInputUnavailable: string;
    send: string;
    stopRun: string;
    runInputQueued: string;
    runInputSteering: string;
    runInputUnapplied: string;
    runInputFilesUnapplied: string;
    runInputRetry: string;
    runInputCancel: string;
    runInputDispatching: string;
  };

  // Sidebar
  sidebar: {
    menu: string;
    openMenu: string;
    hideMenu: string;
    closeMenu: string;
    recentEmpty: string;
    recentLoading: string;
    recentFailed: string;
    recentRetry: string;
    synths: string;
    synthsMark: (count: number) => string;
    synthsMarkOwnerless: (count: number, ownerless: number) => string;
    synthsOff: string;
    synthsUnavailable: string;
    recentChats: string;
    synthChat: (title: string, synth: string) => string;
    colleagueSynthChat: (
      title: string,
      synth: string,
      person: string,
    ) => string;
    newChat: string;
    chats: string;
    demoChats: string;
    scheduledTasks: string;
    files: string;
  };

  // My files: what the person kept, across conversations
  files: {
    smallSize: string;
    saveFull: (support: string, canDelete?: boolean) => string;
    busy: string;
    title: string;
    filterLabel: string;
    filterPlaceholder: string;
    clearFilter: string;
    sortLabel: string;
    sortName: string;
    sortNewest: string;
    foundCount: (found: number, loaded: number) => string;
    noMatches: string;
    noMatchesHint: string;
    description: string;
    empty: string;
    emptyHint: string;
    loadFailed: string;
    retry: string;
    name: string;
    folder: string;
    size: string;
    modified: string;
    actions: string;
    download: string;
    delete: string;
    deleteTitle: string;
    deleteAction: string;
    deleteConfirm: string;
    deleteSharedCopyStays: string;
    deleteChanged: string;
    openAgain: string;
    deleting: string;
    deleted: (name: string) => string;
    deleteFailed: string;
    truncated: (count: number) => string;
    saveToMyFiles: string;
    saving: string;
    saved: (name: string) => string;
    savedToFolder: (name: string, folder: string) => string;
    savedMany: (count: number) => string;
    savedManyToFolder: (count: number, folder: string) => string;
    savedSome: (kept: number, total: number) => string;
    saveFailed: string;
    openMyFiles: string;
    /** The page holding both tabs. */
    pageTitle: string;
  };

  // The company's Shared area: what anyone published, readable by everyone.
  shared: {
    full: (support: string) => string;
    busy: string;
    unchecked: string;
    title: string;
    description: string;
    empty: string;
    emptyHint: string;
    loadFailed: string;
    publishedBy: (who: string) => string;
    publishedByNobody: string;
    publisher: string;
    published: string;
    remove: string;
    removeTitle: string;
    removeConfirm: (name: string) => string;
    removing: string;
    removed: (name: string) => string;
    removeFailed: string;
    truncated: (count: number) => string;
    shareWithEveryone: string;
    sharing: string;
    shared: (name: string) => string;
    sharedInFolder: (name: string, folder: string) => string;
    sharedMany: (count: number) => string;
    sharedManyInFolder: (count: number, folder: string) => string;
    sharedSome: (published: number, total: number) => string;
    shareFailed: string;
    openShared: string;
    undo: string;
    undone: (name: string) => string;
    alreadyShared: (name: string) => string;
    alreadySharedAs: (name: string, sharedAs: string) => string;
    alreadySharedMany: (count: number) => string;
  };

  // Thread-scoped MCP background tasks
  backgroundTasks: {
    label: string;
    title: string;
    description: string;
    active: string;
    recent: string;
    empty: string;
    emptyHint: string;
    loadFailed: string;
    retry: string;
    cancel: string;
    cancelling: string;
    cancelFailed: string;
    cancellationRetrying: (attempt: number) => string;
    notificationRetrying: (attempt: number) => string;
    notificationStopped: string;
    trackingDegraded: string;
    viewDetails: string;
    hideDetails: string;
    detailsFailed: string;
    result: string;
    resultArtifact: string;
    inputRequired: string;
    inputUnavailable: string;
    lastPollError: string;
    created: (time: string) => string;
    updated: (time: string) => string;
    status: {
      submitted: string;
      working: string;
      inputRequired: string;
      completed: string;
      failed: string;
      cancelled: string;
    };
  };

  subagentBatches: {
    providerPause: string;
    jobState: Record<"waiting" | "working" | "done" | "ended", string>;
    jobReasons: Record<string, string>;
    finishedChecks: (finished: number, total: number) => string;
    conversationBusy: string;
    deadlineSummary: (count: number) => string;
    itemDeadline: string;
    unavailableNotice: (finished: number, total: number) => string;
    openPanel: string;
    askAgain: string;
    switchedOff: string;
    dismiss: string;
    followUpPending: string;
    followUpStopped: string;
    label: string;
    title: string;
    description: string;
    workerUnavailable: string;
    empty: string;
    emptyHint: string;
    loadFailed: string;
    active: string;
    recent: string;
    pause: string;
    resume: string;
    cancel: string;
    retryItem: string;
    retryNeedsWorker: string;
    exportResults: string;
    viewItems: string;
    hideItems: string;
    itemsFailed: string;
    progress: (completed: number, total: number) => string;
    limits: (live: number, running: number) => string;
    status: {
      queued: string;
      running: string;
      paused: string;
      completed: string;
      failed: string;
      cancelled: string;
    };
  };

  // Scheduled tasks
  scheduledTasks: {
    quota: {
      count: (count: number, limit: number) => string;
      atLimit: string;
      aboveLimit: (count: number, limit: number) => string;
    };
    refusals: {
      quota: (limit: number) => string;
      quotaWithoutLimit: string;
      messages: Record<string, string>;
      endTimeExhausted: string;
      generic: string;
    };
    notice: {
      failed: (title: string, day: string, time: string) => string;
      failures: (
        title: string,
        count: number,
        day: string,
        time: string,
      ) => string;
      paused: (product: string, title: string, day: string) => string;
      failedTasks: (count: number) => string;
      pausedTasks: (count: number) => string;
      mixedTasks: (count: number, failed: number, paused: number) => string;
      failedMark: (count: number) => string;
      pausedMark: (count: number) => string;
      mixedMark: (count: number) => string;
      timeInZone: (time: string, zone: string) => string;
      open: string;
      openList: string;
      dismiss: string;
      dismissFailed: string;
    };
    outcome: {
      failing: string;
      openConversation: string;
      details: string;
      unknownFailure: string;
      noConversation: string;
      errors: Record<string, string>;
    };
    editor: {
      newTask: string;
      edit: string;
      again: string;
      name: string;
      prompt: (product: string) => string;
      help: string;
      when: string;
      repeat: string;
      once: string;
      frequency: string;
      daily: string;
      weekly: string;
      monthly: string;
      hourly: string;
      custom: string;
      time: string;
      on: string;
      monthDay: string;
      minutes: string;
      zero: string;
      day: string;
      cron: string;
      cronHelp: string;
      next: (times: string) => string;
      changeZone: string;
      zone: string;
      zoneHelp: string;
      city: string;
      device: (place: string) => string;
      noCity: (typed: string) => string;
      clock: (zone: string) => string;
      runs: (schedule: string, zone: string) => string;
      first: (when: string) => string;
      where: string;
      fresh: string;
      freshHelp: string;
      reuse: string;
      reuseHelp: string;
      none: string;
      choose: string;
      change: string;
      wait: string;
      find: string;
      noMatch: (typed: string) => string;
      listHelp: (product: string) => string;
      access: string;
      bounds: string;
      cancel: string;
      schedule: string;
      save: string;
      saving: string;
      retry: string;
      needName: string;
      needPrompt: string;
      needDays: string;
      needDate: string;
      needTime: string;
      past: string;
      soon: string;
      needCron: string;
      badCron: (product: string) => string;
      needChat: string;
      offline: (product: string) => string;
      quota: (limit: number) => string;
      leaveNew: string;
      discardNew: string;
      leaveEdit: string;
      discardEdit: string;
      keep: string;
      leave: string;
      current: string;
      loadFailed: string;
      empty: string;
      more: string;
      noPreview: string;
      taskFailed: string;
      synth: string;
    };
    scheduler: {
      offTitle: string;
      offDescription: string;
      unavailableTitle: string;
      unavailableDescription: string;
      stoppedTitle: string;
      stoppedDescription: string;
      overdue: string;
    };
    actions: {
      edit: string;
      cancelEdit: string;
      pause: string;
      resume: string;
      trigger: string;
      duplicate: string;
      duplicateTitleSuffix: string;
      delete: string;
    };
    deleteConfirm: string;
    errors: {
      create: string;
      update: string;
      pause: string;
      resume: string;
      trigger: string;
      delete: string;
    };
  };

  // Agents
  agents: {
    title: string;
    description: string;
    newAgent: string;
    emptyTitle: string;
    emptyDescription: string;
    featureDisabledTitle: string;
    featureDisabledDescription: string;
    chat: string;
    delete: string;
    deleteConfirm: string;
    deleteSuccess: string;
    newChat: string;
    createPageTitle: string;
    createPageSubtitle: string;
    nameStepTitle: string;
    nameStepHint: string;
    nameStepPlaceholder: string;
    nameStepContinue: string;
    nameStepInvalidError: string;
    nameStepAlreadyExistsError: string;
    nameStepNetworkError: string;
    nameStepCheckError: string;
    nameStepCheckErrorWithDetail: string;
    nameStepApiDisabledError: string;
    nameStepBootstrapMessage: string;
    save: string;
    saving: string;
    saveRequested: string;
    saveHint: string;
    saveCommandMessage: string;
    agentCreatedPendingRefresh: string;
    more: string;
    agentCreated: string;
    startChatting: string;
    backToGallery: string;
    settings: string;
    settingsTitle: string;
    settingsDescription: string;
    settingsModel: string;
    settingsModelDefault: string;
    settingsTemperature: string;
    settingsTemperatureHint: string;
    settingsMaxTokens: string;
    settingsMaxTokensPlaceholder: string;
    settingsThinking: string;
    settingsThinkingOn: string;
    settingsThinkingOff: string;
    settingsReasoningEffort: string;
    settingsInherit: string;
    settingsSaved: string;
    settingsInvalidTemperature: string;
    settingsInvalidMaxTokens: string;
  };

  // Breadcrumb
  breadcrumb: {
    workspace: string;
    chats: string;
  };

  blocking: {
    notFoundDetail: string;
    supportLine: (provider: string) => string;
    supportName: (provider: string) => string;
    loadingWorkspace: string;
    notFoundTitle: string;
    notFoundMessage: string;
    goToStart: string;
    errorTitle: string;
    errorMessage: string;
    retry: string;
  };

  // Workspace
  workspace: {
    settingsSignedIn: (person: string) => string;
    /** Follows the words of the button with the account name. */
    countToCheck: (count: number) => string;
    toCheck: (names: string) => string;
    /** A name that also stands for something in another section. */
    inSection: (name: string, section: string) => string;
    signedInAs: (address: string) => string;
    skipToMessage: string;
    skipToContent: string;
    offlineHeading: string;
    offlineUnknownHeading: string;
    offlineBody: string;
    offlineLastTried: (time: string, seconds: number) => string;
    offlineTryNow: string;
    settingsAndMore: string;
    providerSupport: (providerName: string) => string;
    about: string;
    /** About, for a workspace that carries a company's name. */
    logout: string;
    gatewayUnavailable: string;
    gatewayUnavailableRetrying: string;
    connectionUnreachable: string;
    connectionRestored: string;
    modelLoadFailed: string;
    /** For those who see token counts. */
    modelLoadFailedWithCounts: string;
    modelLoadRetry: string;
    modelLoadRetrying: string;
  };

  // Download all my data
  accountExport: {
    menuItem: string;
    title: string;
    description: string;
    onlyYours: string;
    closeAnytime: string;
    keepsGoing: string;
    start: string;
    preparing: string;
    stop: string;
    stopped: string;
    deleted: string;
    singleFile: string;
    download: string;
    downloaded: string;
    lessThanMB: string;
    keptWhileDownloading: string;
    allDownloaded: string;
    whatIsInside: string;
    deleteNow: string;
    deleteFailed: string;
    gone: string;
    noSpace: string;
    failed: string;
    tryAgain: string;
    busy: string;
    unavailable: string;
    loadFailed: string;
    conversationsProgress: (done: number, total: number) => string;
    filesProgress: (done: number, total: number) => string;
    ready: (time: string) => string;
    part: (number: number, count: number) => string;
    downloadPart: (number: number, count: number) => string;
    multiPart: (count: number) => string;
    megabytes: (amount: string) => string;
    gigabytes: (amount: string) => string;
    availableUntil: (time: string) => string;
    todayAt: (time: string) => string;
    skipped: (count: number) => string;
    noSpaceAdmin: (provider: string) => string;
  };

  // Conversation
  reply: {
    copy: string;
    copied: string;
    more: string;
    menuTitle: string;
    again: string;
    againFailed: string;
    againDetail: string;
    edit: string;
    editDetail: string;
    branchDetail: string;
    stopped: string;
    stoppedDetail: string;
    stoppedBeforeReply: string;
    reconnecting: string;
    reconnectingDetail: (product: string) => string;
    interrupted: string;
    interruptedDetail: string;
    working: string;
    workingStep: (sentence: string) => string;
    elapsedSeconds: (seconds: number) => string;
    stepDidNotFinish: (sentence: string) => string;
    showSteps: string;
    hideSteps: string;
    stepCount: (count: number) => string;
    filesRead: (count: number) => string;
    filesCreated: (count: number) => string;
    filesReadAndCreated: (read: number, created: number) => string;
    tableName: (subject: string) => string;
    tableHint: string;
    tableEnd: string;
    openFile: (name: string, kind: string) => string;
    downloadFile: (name: string) => string;
    downloadBoth: string;
    downloadAll: (count: number) => string;
    word: string;
    excel: string;
    powerpoint: string;
    pdf: string;
    text: string;
    picture: string;
    genericFile: (extension: string) => string;
    unnamedKind: string;
    shared: string;
    saved: string;
  };
  newChat: {
    heading: string;
    gettingReady: (product: string) => string;
    waitingToSend: (product: string) => string;
    attach: string;
    attachDetail: string;
    voice: string;
    voiceDetail: string;
    type: string;
    typeDetail: string;
    startAnother: string;
    answerPlaceholder: string;
    useApp: (product: string, app: string) => string;
    useAppDetail: string;
    useChatApp: (product: string) => string;
    appsEither: (apps: string[]) => string;
    appsAndMore: (first: string, second: string, total: number) => string;
  };
  composer: {
    stopCurrent: string;
    message: string;
    placeholder: string;
    attach: string;
    attachmentLimit: (count: number) => string;
    attachTitle: string;
    device: string;
    speak: string;
    options: string;
    modelAnswersOneWay: (model: string) => string;
    care: string;
    quick: string;
    quickHelp: string;
    normal: string;
    normalHelp: string;
    thorough: string;
    thoroughHelp: string;
    advanced: string;
    polish: string;
    polishHelp: string;
    stop: string;
    timing: string;
    queue: string;
    queueHelp: string;
    steer: string;
    steerHelp: string;
    queued: string;
    steering: string;
    applied: string;
    unapplied: string;
    notSent: string;
    signedOut: string;
    signIn: string;
    retry: string;
    longTitle: string;
    longDetail: string;
    model: string;
    failed: string;
    answering: (setting: string) => string;
    attachFor: (name: string) => string;
    limits: (count: number, single: string, total: string) => string;
    remove: (name: string) => string;
    stillWriting: (product: string) => string;
    offline: (product: string) => string;
    notAdded: (name: string) => string;
    notAddedCount: (count: number) => string;
    oneLimit: (size: string) => string;
    countLimit: (count: number) => string;
    totalLimit: (size: string) => string;
  };

  chatHeader: {
    downloadFile: (name: string) => string;
    closeBrowser: string;
    more: string;
    files: string;
    filesTitle: string;
    fileCount: (n: number) => string;
    noFiles: string;
    download: string;
    markdown: string;
    json: string;
    scheduled: string;
    scheduleCount: (n: number) => string;
    taskOrigin: (title: string) => string;
    openTask: string;
    manualTime: (when: string) => string;
    scheduledTime: (when: string) => string;
    taskFailed: (why: string) => string;
    active: string;
    activeCount: (n: number) => string;
    rename: string;
    name: string;
    emptyName: string;
    delete: string;
    deleteConfirm: (name: string) => string;
    deleted: string;
    share: string;
    shareHint: string;
    stopShare: string;
    sharedHint: (day: string) => string;
    sharedCopy: string;
    sharedEarlierCopy: (asOf: string) => string;
    openSharedCopy: string;
    shareAgain: string;
    replacesSharedCopy: (asOf: string) => string;
    shared: string;
    unshared: string;
    outside: string;
    peopleControl: (n: number) => string;
    peopleCount: (n: number) => string;
    openSynth: (name: string) => string;
    shareSynth: (name: string) => string;
    synthFiles: string;
    leave: string;
    you: string;
  };

  conversation: {
    noMessages: string;
    startConversation: string;
    branchCreated: string;
    branchFailed: string;
    streamReplayGap: string;
    sandboxBusy: string;
    streamServerError: (status: number) => string;
    outlineLabel: string;
    outlineAttachmentFallback: string;
  };

  // Chats
  chats: {
    searchChats: string;
    clearSearch: string;
    emptyTitle: string;
    emptyHint: (product: string) => string;
    loadFailed: string;
    today: string;
    yesterday: string;
    scheduledStart: string;
    scheduledAnswers: string;
    optionsFailed: string;
    moreForChat: (title: string) => string;
    renameChatTitle: string;
    chatName: string;
    missingChatName: string;
    deleteChatAction: string;
    deleteChatTitle: string;
    renameChatFailed: string;
    savingName: string;
    pinnedChat: string;
    taskCheckFailed: string;
    taskWarning: (count: number) => string;
    deleteChatHint: string;
    sharedWithEveryone: string;
    sharedCopyStays: string;
    deletedChat: (title: string) => string;
    deleteChat: string;
    deleteConfirm: (title: string) => string;
    deleteFailed: string;
    deleting: string;
    conversations: string;
    messages: string;
    userRole: string;
    assistantRole: string;
    readingHistory: string;
    stillReading: string;
    messagesUnavailable: string;
    noMatchingMessages: string;
    messageContext: string;
    openConversation: string;
    messageUnavailable: string;
    contextFailed: string;
    branchLabel: (title: string, parentTitle: string) => string;
    moreResults: string;
    moreResultsFailed: string;
    searchFailed: string;
    retrySearch: string;
    searching: string;
    noMatchingTitle: (query: string) => string;
    loadingMore: string;
    loadOlderChats: string;
    pinChat: string;
    unpinChat: string;
    pinFailed: string;
    unpinFailed: string;
    pinChatFailed: string;
  };

  // Sidecar
  sidecar: {
    title: string;
    open: string;
    close: string;
    delete: string;
    deleteConfirm: string;
    deleteSuccess: string;
    deleteFailed: string;
    addToConversation: string;
    askInSideChat: string;
    reference: string;
    selectedTextFragment: string;
    selectedTextFragments: string;
    clearReferences: string;
    emptyTitle: string;
    emptyDescription: string;
    placeholder: string;
    send: string;
    sendFailed: string;
    noContext: string;
    continuing: string;
    selectionCrossesMessages: string;
  };

  // Channels
  channels: {
    title: string;
    connect: string;
    modify: string;
    reconnect: string;
    disconnect: string;
    connected: string;
    notConnected: string;
    pending: string;
    revoked: string;
    disabled: string;
    unconfigured: string;
    unavailable: string;
    unavailableShort: string;
    tryAgain: string;
    setupTitle: (name: string) => string;
    unlink: (name: string) => string;
    restoreNotifications: string;
    connectAnother: string;
    askAdmin: string;
    disable: (name: string) => string;
    settingsChanged: string;
    checkValues: string;
    codeLimit: string;
    credentialStorage: string;
    workspaceId: (id: string) => string;
    accountId: (id: string) => string;
    connectionId: (id: string) => string;
    disabling: (name: string) => string;
    disableTitle: (name: string) => string;
    disableImpact: (name: string) => string;
    saved: string;
    unconfirmed: string;
    bindingTitle: (name: string) => string;
    setupEditTitle: (name: string) => string;
    setupDescription: string;
    saveAndConnect: string;
    saveChanges: string;
    descriptions: Record<string, string>;
    connectedAs: (name: string) => string;
  };

  // Page titles (document title)
  pages: {
    appName: string;
    chats: string;
    newChat: string;
    untitled: string;
  };

  // Tool calls
  toolCalls: {
    moreSteps: (count: number) => string;
    lessSteps: string;
    executeCommand: string;
    presentFiles: string;
    showWebPage: string;
    proposeAssignment: string;
    needYourHelp: string;
    useTool: (toolName: string) => string;
    searchForRelatedInfo: string;
    searchForRelatedImages: string;
    searchFor: (query: string) => string;
    searchForRelatedImagesFor: (query: string) => string;
    searchOnWebFor: (query: string) => string;
    viewWebPage: string;
    listFolder: string;
    readFile: string;
    writeFile: string;
    clickToViewContent: string;
    writeTodos: string;
    skillInstallTooltip: string;
    browserNavigate: (url: string) => string;
    browserNavigateGeneric: string;
    browserClick: string;
    browserType: string;
    browserSnapshot: string;
    browserGetText: string;
    browserBack: string;
    browserScreenshot: string;
    browserClose: string;
  };

  humanInput: {
    submitFailed: string;
    answered: string;
    pending: string;
    readOnly: string;
    otherLabel: string;
    otherPlaceholder: string;
    submit: string;
    emptyError: string;
    requiredError: string;
    requiredA11yLabel: string;
    selectPlaceholder: string;
    answeredValue: (value: string) => string;
  };

  // Uploads
  uploads: {
    filesFull: (file: string, support: string, canDelete?: boolean) => string;
    uploading: string;
    uploadingFiles: string;
    limitsHint: (
      maxFiles: number,
      maxFileSize: string,
      maxTotalSize: string,
    ) => string;
    filesTooLarge: (files: string, maxFileSize: string) => string;
    tooManyFiles: (count: number, maxFiles: number) => string;
    totalSizeTooLarge: (count: number, maxTotalSize: string) => string;
  };

  // Subtasks
  interruptedReply: typeof interruptedReplyEn;
  subtasks: {
    subtask: string;
    count: (count: number) => string;
    executing: (count: number) => string;
    in_progress: string;
    completed: string;
    failed: string;
  };

  // Token Usage
  tokenUsage: {
    label: string;
    input: string;
    output: string;
    total: string;
    unavailableShort: string;
    collecting: string;
  };

  contextUsage: {
    label: string;
    title: string;
    badgeAriaLabel: (percentage: string) => string;
  };

  // Shortcuts
  shortcuts: {
    searchActions: string;
    noResults: string;
    actions: string;
    keyboardShortcuts: string;
    keyboardShortcutsDescription: string;
    openCommandPalette: string;
    toggleSidebar: string;
  };

  // Settings
  settings: {
    providerEnablement: string;
    customizationUnavailable: string;
    title: string;
    sections: {
      account: string;
      appearance: string;
      channels: string;
      memory: string;
      tools: string;
      subagents: string;
      skills: string;
      notification: string;
      customAgents: string;
      about: string;
      people: string;
      /** Where the section lists the people, too. */
      peopleList: string;
      /** The page inside it, as the button that opens it. */
      peopleMessage: string;
    };
    navigation: {
      sectionsLabel: string;
      back: string;
      more: string;
      administrators: string;
      system: string;
      notificationsUnavailable: string;
      notificationsBlocked: string;
      on: string;
      off: string;
      telegramUnavailable: string;
      telegramNotConnected: string;
      telegramWaiting: string;
      telegramDisconnected: string;
      bots: (count: number) => string;
      facts: (count: number) => string;
      noFacts: string;
      reconnect: (count: number) => string;
      connected: (count: number) => string;
      noneConnected: string;
      noConnectionsEnabled: string;
      version: string;
      versionAndSupport: string;
      advanced: string;
      seats: (used: number, allowed: number) => string;
      notSwitchedOn: (provider: string | null) => string;
      notAvailable: string;
    };
    customAgents: { body: string; open: string };
    memory: {
      title: string;
      description: string;
      inShort: string;
      facts: string;
      addFact: string;
      factTitle: string;
      editFactTitle: string;
      addFactSuccess: string;
      editFactSuccess: string;
      clearAll: string;
      clearWarning: string;
      clearAllConfirmTitle: string;
      clearAllSuccess: string;
      factDeleteConfirmTitle: string;
      factDeleteConfirmDescription: string;
      factDeleteSuccess: string;
      factContentLabel: string;
      factValidationContent: string;
      noFacts: string;
      summaryReadOnly: string;
      memoryFullyEmpty: string;
      searchPlaceholder: string;
      noMatches: string;
      loadFailed: string;
      changeUnconfirmed: string;
      addAction: string;
      change: string;
      deleteAction: string;
      openConversation: string;
      unknownDate: string;
      clearAllConfirmDescription: (count: number) => string;
      manualRow: (date: string) => string;
      conversationRow: (date: string) => string;
      manualOrigin: (date: string) => string;
      conversationOrigin: (date: string) => string;
      tryAgain: string;
      markdown: {
        overview: string;
        userContext: string;
        work: string;
        personal: string;
        topOfMind: string;
        historyBackground: string;
        recentMonths: string;
        earlierContext: string;
        longTermBackground: string;
        updatedAt: string;
        facts: string;
        empty: string;
        table: {
          category: string;
          confidence: string;
          confidenceLevel: {
            veryHigh: string;
            high: string;
            normal: string;
            unknown: string;
          };
          content: string;
          source: string;
          createdAt: string;
          view: string;
        };
      };
    };
    appearance: {
      namedTheme: string;
      chooseTheme: string;
      darkOnly: string;
      darkExplanation: (name: string) => string;
      notOffered: string;
      standard: string;
      loadFailed: (name: string) => string;
      syncHint: string;
      category: string;
      categoryCount: (category: string, count: number) => string;
      themesIn: (category: string) => string;
      defaultCategory: (category: string) => string;
      theDefault: string;
      using: (theme: string) => string;
      usingChanged: (theme: string, original: string) => string;
      undo: string;
      done: string;
      themeTitle: string;
      system: string;
      light: string;
      dark: string;
      languageTitle: string;
      browserHint: string;
      tokenCounts: string;
    };
    about: {
      askAdministrator: string;
      technicalScreens: string;
      providedBy: (provider: string) => string;
      support: string;
      opensSupport: (provider: string) => string;
      version: string;
      copy: string;
      copied: string;
      copyFailed: string;
      versionHint: string;
      providerVersionHint: (provider: string) => string;
      unnamedProviderVersionHint: string;
    };
    tools: {
      connection: {
        /** A sentence of its own. */
        givenCount: (n: number) => string;
        /** The same inside a row's line, without a full stop. */
        givenInLine: (n: number) => string;
        changedFor: (n: number) => string;
        removeBody: (name: string, n: number) => string;
        discardJson: string;
        changed: string;
        add: string;
        setUp: (name: string) => string;
        changeSetup: string;
        remove: string;
        switchOn: (name: string) => string;
        switchOffTitle: (name: string) => string;
        switchOffBody: (name: string, n: number) => string;
        switchOff: string;
        switchingOff: string;
        /** `why` is the server's own sentence, where it gave one. */
        notSwitched: (name: string, on: boolean, why?: string) => string;
        savedNotApplied: (provider: string) => string;
        formDescription: string;
        name: string;
        url: string;
        token: string;
        description: string;
        tokenHelp: string;
        more: string;
        transport: string;
        http: string;
        sse: string;
        json: string;
        saveCheck: string;
        check: string;
        checking: string;
        saved: string;
        unavailable: string;
        nameRule: string;
        duplicate: string;
        secureAddress: string;
        tokenFormat: string;
        literal: string;
        connected: (n: number) => string;
        reasons: {
          unreachable: string;
          refused: string;
          "not-mcp": string;
          timeout: string;
          "bad-token-format": string;
          "address-not-public": string;
        };
      };
      title: string;
      description: string;
      agentGrantScope: string;
      adminRequired: string;
      empty: string;
      addServer: string;
      addServerDescription: string;
      addServerPlaceholder: string;
      serverDefinitionLabel: string;
      definitionEmpty: string;
      definitionInvalidJson: string;
      definitionRootNotObject: string;
      definitionNoServers: string;
      definitionServerNotObject: string;
      editServer: string;
      editServerDescription: string;
      editSingleServer: string;
      editServerNameMismatch: string;
      serverAlreadyExists: string;
      removeServer: string;
      unnamedServer: string;
    };
    subagents: {
      title: string;
      description: string;
      executionNote: string;
      adminNote: string;
      create: string;
      empty: string;
      sourceBuiltin: string;
      sourceConfig: string;
      sourceManaged: string;
      conflict: string;
      overridden: string;
      createTitle: string;
      editTitle: string;
      name: string;
      nameHint: string;
      displayName: string;
      descriptionLabel: string;
      systemPrompt: string;
      model: string;
      inheritModel: string;
      tools: string;
      skills: string;
      listModeAll: string;
      listModeNone: string;
      listModeSelected: string;
      listNamesPlaceholder: string;
      maxTurns: string;
      timeout: string;
      created: string;
      saved: string;
      deleted: string;
      deleteConfirm: string;
      bindingTitle: string;
      bindingDescription: string;
      allAllowed: string;
      noneAllowed: string;
      selectedAllowed: string;
      missing: string;
    };
    channels: {
      title: string;
      description: string;
      disabled: string;
    };
    skills: {
      provided: string;
      bundledPublic: string;
      publicToggleScope: string;
      privateSkills: string;
      cloneProvided: string;
      cloneTitle: string;
      cloneDescription: string;
      sourceLabel: string;
      nameLabel: string;
      overrideLabel: string;
      overrideDescription: string;
      copyAction: string;
      copyPending: string;
      sourcePlaceholder: string;
      previewFiles: string;
      privateOrigin: string;
      baselineOverride: string;
      copySuccess: string;
      archiveOverride: string;
      title: string;
      description: string;
      createSkill: string;
      emptyTitle: string;
      emptyDescription: string;
      emptyButton: string;
      adminRequired: string;
      installAdminRequired: string;
      installUnavailable: string;
      installFromFile: string;
      installingArchive: string;
      invalidArchive: string;
      archiveTooLarge: string;
      installFailed: string;
    };
    notification: {
      title: string;
      description: string;
      requestPermission: string;
      denied: string;
      deniedHint: string;
      testButton: string;
      testTitle: string;
      testBody: string;
      notSupported: string;
      notSupportedHint: string;
      sent: string;
      browserHint: string;
    };
    account: {
      seats: (count: number, max: number) => string;
      noSeats: (max: number | null, provider: string) => string;
      noSeatsSignOn: (max: number, provider: string) => string;
      companySignInNamed: (name: string) => string;
      companySignIn: string;
      passwordSignIn: string;
      administrator: string;
      downloadHint: string;
      changePasswordTitle: string;
      currentPassword: string;
      newPassword: string;
      passwordHint: string;
      showPasswords: string;
      passwordSessions: string;
      passwordCurrentRequired: string;
      passwordTooShort: string;
      passwordCurrentWrong: string;
      passwordTooCommon: string;
      passwordFailed: string;
      passwordChangedSuccess: string;
      networkError: string;
      signOut: string;
      signOutHint: string;
      addPersonTitle: string;
      addPersonDescription: string;
      addPersonEmail: string;
      addPersonSubmit: string;
      addPersonAdding: string;
      addPersonAdded: string;
      addPersonOneTimePassword: string;
      addPersonHandOver: string;
      addPersonCopy: string;
      addPersonCopied: string;
      addPersonAnother: string;
    };
    acknowledge: {
      emptyTitle: string;
      emptyDescription: string;
    };
  };

  // Login / Auth
  login: {
    signInTitle: string;
    createAccountTitle: string;
    email: string;
    password: string;
    signupEmail: string;
    signupEmailPlaceholder: string;
    signupPasswordPlaceholder: string;
    showPassword: string;
    hidePassword: string;
    rememberMe: string;
    rememberMeDescription: string;
    setupRememberMe: string;
    setupRememberMeDescription: string;
    pleaseWait: string;
    signIn: string;
    setupSignIn: string;
    signingIn: string;
    createAccount: string;
    createAdminAccount: string;
    adminSetupRequiredTitle: string;
    adminSetupRequiredDescription: string;
    orContinueWith: string;
    companyAccount: string;
    continueWith: (name: string) => string;
    opening: (name: string) => string;
    troubleSigningIn: string;
    forgotPassword: string;
    signedOut: string;
    noAccountSignUp: string;
    haveAccountSignIn: string;
    networkError: string;
    serviceUnavailableTitle: string;
    serviceUnavailableDescription: string;
    retry: string;
    offlineBody: string;
    offlineCountdown: (seconds: number) => string;
    offlineTrying: string;
    emailRequired: string;
    passwordRequired: string;
    invalidCredentials: [string, string];
    tooManyTries: [string, string];
    passwordsUnavailable: [string, string];
    failed: [string, string];
    accessOff: [string, string];
    newLink: [string, string];
    noAccess: [string, string];
    wrongAccount: [string, string];
    noSeats: [string, string];
    emailUnusable: [string, string];
    emailTaken: [string, string];
    companyAccountDenied: [string, string];
    noSignInOffered: [string, string];
  };
  /** What the reader is told of links made for their own account. */
  ownLinks: {
    title: string;
    cannot: string;
    /** To whoever signs in with a company account. */
    company: string;
    about: string;
    none: string;
    notLoaded: string;
    /** A time is null where it cannot be read. */
    madeBy: (by: LinkMaker, when: string | null) => string;
    usedAt: (when: string | null) => string;
    notUsed: string;
    over: string;
    today: (time: string) => string;
    yesterday: (time: string) => string;
    failed: string;
    used: (
      at: { day: string; time: string } | null,
      by: LinkMaker,
      made: string | null,
    ) => string;
    notYou: string;
    ok: string;
  };
  passwordLink: {
    setUpTitle: string;
    newPasswordTitle: string;
    /** What stands before and after the address. */
    signInAs: [string, string];
    choose: string;
    save: string;
    notSaved: string;
    otherTitle: string;
    otherBody: (address: string, person: string) => string;
    otherHint: string;
    deadTitle: string;
    deadBody: string;
    signedInAs: (person: string) => string;
    open: string;
    noKey: string;
  };
  telegramBots: {
    policy: {
      heading: string;
      count: (values: {
        name: string;
        connected: number;
        people: number;
      }) => string;
      label: (values: { name: string }) => string;
      allowed: { title: string; help: (values: { name: string }) => string };
      protected: { title: string; help: (values: { name: string }) => string };
      off: { title: string; help: (values: { name: string }) => string };
      save: string;
      offConfirm: {
        title: (values: { name: string }) => string;
        none: string;
        some: (values: { count: number }) => string;
        button: string;
      };
      saved: {
        allowed: (values: { name: string }) => string;
        protected: (values: { name: string }) => string;
        off: (values: { name: string }) => string;
      };
      failed: string;
    };
    sectionLabel: string;
    chatName: string;
    list: {
      intro: string;
      introWithCustomAgents: string;
      count: (values: { used: number; limit: number }) => string;
    };
    kind: {
      synth: string;
      synthOwned: (values: { owner: string }) => string;
      synthOwnerless: string;
      custom_agent: string;
    };
    row: {
      lastUsed: (values: { date: string; time: string }) => string;
      lastToday: (values: { time: string }) => string;
      menuTitle: (values: { name: string }) => string;
      neverUsed: string;
      open: string;
      connect: string;
      change: string;
    };
    short: {
      none: string;
      connected: string;
      waiting: string;
      attention: string;
      off: string;
    };
    card: {
      state: (values: { state: string }) => string;
    };
    page: {
      label: string;
      renameNote: (values: { name: string }) => string;
      deleteNote: (values: { name: string; count: number }) => string;
    };
    action: {
      settings: string;
      connect: string;
      open: string;
      openChat: string;
      changePolicy: string;
      newLink: string;
      reconnect: string;
      pasteToken: string;
      applyProfile: string;
      otherAccount: string;
      disconnect: string;
      remove: string;
      tryAgain: string;
      tryNow: string;
      thatWasMe: string;
      useHere: string;
    };
    offer: {
      tip: (values: { name: string }) => string;
      chatTitle: string;
      chatBody: string;
      /** For a tenant with a company name, which the product's name does not replace here. */
      later: string;
    };
    sidebar: {
      attention: (values: { count: number }) => string;
    };
    notice: { agentDeleted: (values: { name: string }) => string };
    setup: {
      protected: (values: { name: string }) => string;
      title: (values: { name: string }) => string;
      step: (values: { number: number }) => string;
      continue: string;
      intro: (values: { name: string }) => string;
      fault: string;
      onPhone: string;
      onPhoneLink: string;
      onPhoneQr: string;
      before: {
        synth: (values: { name: string }) => string;
        title: string;
        points: readonly string[];
        voice: (values: { transcriber: string }) => string;
        again: string;
        show: string;
      };
      step1: {
        title: string;
        open: string;
        intro: string;
        haveToken: string;
        copiedMark: string;
        copied: (values: { username: string }) => string;
        a: string;
        b: (values: { botName: string }) => string;
        c: (values: { username: string }) => string;
        copyAgain: string;
        another: string;
        d: string;
        public: string;
        helpTitle: string;
        helpTaken: string;
        helpTooMany: string;
        helpCopy: string;
      };
      step2: {
        title: string;
        label: string;
        placeholder: string;
        paste: string;
        check: string;
        back: string;
        hint: string;
        checking: string;
      };
      timezone: {
        ask: string;
        label: string;
      };
      step3: {
        title: string;
        qr: string;
        chatIntro: (values: { username: string }) => string;
        waiting: string;
        hint: string;
        expired: string;
      };
      done: {
        title: (values: { name: string }) => string;
        body: (values: { telegramName: string }) => string;
        notYou: string;
        locale: (values: { language: string; timezone: string }) => string;
        quiet: (values: { start: string; end: string }) => string;
        change: string;
        profileLater: string;
        next: (values: { nextName: string }) => string;
        close: string;
      };
    };
    transcriber: {
      openai: string;
      gemini: string;
    };
    refusal: {
      format: string;
      rejected: string;
      inUseSelf: (values: { other: string; name: string }) => string;
      inUseOther: string;
      agentLinked: (values: { name: string }) => string;
      webhook: string;
      unreachable: string;
      tooManyCodes: string;
      agentGone: (values: { name: string }) => string;
      ceiling: string;
      noTimezone: string;
      gone: string;
      failed: string;
    };
    state: {
      notAllowed: (values: { name: string }) => string;
      notAllowedConnect: (values: { name: string }) => string;
      ownNotAllowed: (values: { name: string }) => string;
      ownNotAllowedConnect: (values: { name: string }) => string;
      noAccess: (values: { name: string }) => string;
      paused: (values: { name: string }) => string;
      cannotWork: (values: { name: string }) => string;
      connectedProtected: (values: {
        name: string;
        telegramName: string;
      }) => string;
      sectionPaused: string;
      none: string;
      preparing: string;
      waiting: string;
      expired: string;
      replaced: (values: { name: string }) => string;
      connected: (values: { telegramName: string }) => string;
      profileStale: string;
      held: string;
      blocked: (values: { name: string }) => string;
      conflict: string;
      conflictFix: {
        pasted: string;
      };
      conflictStopped: string;
      conflictWebhook: string;
      afterConflict: {
        agent: (values: { time: string }) => string;
        chat: (values: { time: string }) => string;
        custom_agent: (values: { time: string }) => string;
      };
      tokenRejected: string;
      unreachable: string;
      limited: string;
      deliveryPending: string;
      deliveryFailed: string;
      stopped: (values: { admin: boolean; provider: string }) => string;
      unreadableHost: (values: { provider: string | null }) => string;
      unreadableKey: string;
      agentGone: (values: { name: string }) => string;
    };
    profile: {
      nameCut: (values: { shortened: string }) => string;
    };
    token: {
      title: (values: { name: string }) => string;
      body: string;
      retryPaste: string;
      pasteOnceMore: string;
      completedRemoved: string;
      completedChanged: string;
      replaceFailed: string;
      savedRetry: string;
      same: string;
    };
    confirm: {
      useHere: {
        title: string;
        body: string;
      };
      thatWasMe: {
        title: string;
        body: string;
        button: string;
      };
      otherAccount: {
        title: string;
        body: (values: { telegramName: string }) => string;
        button: string;
      };
      remove: {
        title: (values: { name: string }) => string;
        body: (values: { name: string }) => string;
        button: string;
      };
      lost: {
        title: (values: { count: number }) => string;
        body: (values: { count: number }) => string;
      };
    };
    lost: {
      title: string;
      body: string;
      button: string;
    };
    toast: {
      tokenReplaced: (values: { name: string }) => string;
      botReplaced: string;
      profileApplied: string;
      thatWasMe: string;
      usedHere: string;
      disconnected: string;
      removed: string;
      lost: string;
    };
    unavailable: {
      off: (values: {
        admin: boolean;
        provider: string;
        paused?: boolean;
      }) => string;
      offKept: (values: {
        admin: boolean;
        provider: string;
        paused?: boolean;
      }) => string;
      notSetUp: string;
      setupAskAdmin: string;
      setupAskProvider: (values: { provider: string }) => string;
      secretMissing: string;
      secretInvalid: string;
      hostChanged: (values: { provider: string | null }) => string;
      polledElsewhere: string;
      unknown: string;
      askAdmin: string;
      next: (values: { provider: string }) => string;
      reference: (values: { code: string }) => string;
      limitPerson: (values: { count: number }) => string;
      limitAll: (values: { admin: boolean; provider: string }) => string;
      loadError: string;
    };
    prefs: {
      title: string;
      language: {
        label: string;
        body: string;
      };
      timezone: {
        label: string;
        body: string;
      };
      intro: string;
      notify: { label: string; all: string; questions: string; none: string };
      quiet: {
        label: string;
        body: (values: {
          start: string;
          end: string;
          summaryWaits: boolean;
        }) => string;
        from: string;
        to: string;
        same: string;
      };
      summary: {
        label: string;
        body: (values: { time: string }) => string;
        afterQuiet: (values: { end: string }) => string;
        at: string;
      };
      mute: string;
      badTime: string;
      inChat: string;
      saved: string;
      failed: string;
    };
    admin: {
      title: string;
      counts: (values: {
        bots: number;
        people: number;
        polling: number;
        failing: number;
        held: number;
      }) => string;
      none: string;
      limits: (values: { perPerson: number; limit: number }) => string;
      private: string;
      voiceOn: (values: { transcriber: string }) => string;
      voiceOff: (values: { provider: string }) => string;
    };
    webPage: {
      work: string;
      memory: string;
      conversations: string;
      addSynth: string;
      telegram: string;
      scheduled: string;
      account: string;
    };
  };
}
