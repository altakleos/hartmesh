import { useCallback, useEffect, useRef, useState } from "react";

/**
 * A press of "Send" while the chat's model is being read waits for it. The
 * button may not be withdrawn meanwhile: Enter would then be lost without a word.
 *
 * `known()` resolves once `waits` has ended. It rejects when `scope` changes or
 * the box goes away, so that nothing is sent from another chat.
 */
export function usePressWaits(waits: boolean, scope: string) {
  const now = useRef(waits);
  now.current = waits;
  const pressed = useRef<((known: boolean) => void) | null>(null);
  const [isPressed, setPressed] = useState(false);
  const settle = useCallback((known: boolean) => {
    const settled = pressed.current;
    pressed.current = null;
    if (!settled) return;
    setPressed(false);
    settled(known);
  }, []);
  // First: another chat may also be one whose model is known.
  useEffect(() => () => settle(false), [scope, settle]);
  useEffect(() => {
    if (!waits) settle(true);
  }, [waits, settle]);

  const known = useCallback(async () => {
    if (!now.current) return;
    // The first press counts.
    if (pressed.current) throw new Error("A message is waiting already.");
    const inTime = await new Promise<boolean>((resolve) => {
      pressed.current = resolve;
      setPressed(true);
    });
    if (!inTime)
      throw new Error("The chat was left before its model was known.");
  }, []);
  /** True from a press that waits until it goes on or is given up. */
  const waiting = useCallback(() => pressed.current !== null, []);
  return { isPressed, known, waiting };
}
