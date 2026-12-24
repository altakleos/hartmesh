import { selectAgentInstances } from "./api";
import { useFeatures } from "./hooks";

/** Whether the new beginning of a synth is open here. It reads what the page has already asked for. */
export function useSynthStart(): boolean {
  const { data } = useFeatures(selectAgentInstances, { refetchOnMount: false });
  return data?.start === true;
}
