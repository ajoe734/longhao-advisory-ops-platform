import { useRef, useState } from "react";
import { ResearchProblem } from "./api";
import { errorText } from "./view";

type Attempt = { run: () => Promise<unknown>; success: string };

/** One command at a time. An unknown outcome keeps the exact request, so a retry can only repeat the original. */
export function useCommand<T>(submit: (body: T, key: string) => Promise<unknown>, onChanged: (text: string) => void,
  onRejected?: (problem: ResearchProblem) => void) {
  const sending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<ResearchProblem | null>(null);
  const [pending, setPending] = useState<Attempt | null>(null);
  async function execute(attempt: Attempt) {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setProblem(null);
    try {
      await attempt.run();
      setPending(null);
      onChanged(attempt.success);
    } catch (failure) {
      setProblem(failure instanceof ResearchProblem ? failure : null);
      if (!(failure instanceof ResearchProblem) || failure.status === 408 || failure.status >= 500) {
        setPending(attempt);
      } else {
        setPending(null);
        if (onRejected) onRejected(failure);
        else if (failure.status === 412) onChanged("版次已更新，請重新核對後送出。");
      }
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }
  function send(body: T, key: string, success: string) {
    // Capture this render's API, target and If-Match along with the exact payload and key.
    if (!pending) return execute({ run: () => submit(body, key), success });
  }
  const error = pending ? ["結果未知，請以原操作確認結果。", problem?.correlationId].filter(Boolean).join(" · ")
    : problem ? errorText(problem) : "";
  return { busy, problem, clear: () => setProblem(null), send, error,
    retry: pending ? () => void execute(pending) : null };
}
