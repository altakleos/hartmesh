let row: string | null = null;

/** The row a list has to give the focus to when the way back leads to it. */
export function leaveFor(task: string) {
  row = task;
}

/** Only once: a list that is opened later begins at its top. */
export function takeRow() {
  const taken = row;
  row = null;
  return taken;
}
