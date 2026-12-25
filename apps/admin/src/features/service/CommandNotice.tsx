import { StatePanel } from "../../shell/states";
import { taipeiTime } from "../../shell/runtime";
import type { useCommand } from "./useCommand";

export function CommandNotice({ command }: { command: ReturnType<typeof useCommand> }) {
  const { state } = command;
  switch (state.phase) {
    case "idle": return null;
    case "sending": return <p role="status">{state.request.label}送出中，請勿重複送出。</p>;
    case "done": return <p role="status">{state.message}</p>;
    case "refused": return <p role="alert">{state.message}</p>;
    case "unknown": return <>
      <StatePanel kind="unknown" request={state.request.key} owner="目前承辦" sent={taipeiTime(state.request.sent)} last="尚未取得回覆"
        guidance={`${state.request.label}只能沿用原請求確認結果，不會重複建立。`} />
      <button type="button" onClick={command.retry}>沿用原請求確認結果</button>
    </>;
  }
}
