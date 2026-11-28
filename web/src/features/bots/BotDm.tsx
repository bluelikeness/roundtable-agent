// 봇 메뉴 "DM 보내기": 방을 만들지 않고 그 봇에게만 글을 보낸다(허브 /api/bots/<봇>/dm).
// 주고받은 글은 허브에 남는다. 창을 닫았다 열어도 보이고, 닫은 사이에 온 답(늦은 답 포함)도 다음에 열면 보인다.
// 창이 열려 있는 동안 몇 초마다 새 글을 읽는다(WebSocket 이벤트는 쓰지 않는다).
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/rest";
import type { DmLine } from "../../api/types";
import { absolute } from "../../lib/time";
import { errorText } from "../../store";
import { FileList } from "../files/FileList";

const POLL_MS = 3000;

function who(role: string, bot: string): string {
  if (role === "me") return "나";
  if (role === "late") return `${bot} (늦은 답)`;
  if (role === "err") return "!";
  return bot;
}

export function BotDmBody({ bot }: { bot: string }) {
  const [text, setText] = useState("");
  const [lines, setLines] = useState<DmLine[] | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const lastId = useRef(0);
  const listRef = useRef<HTMLUListElement>(null);

  const merge = useCallback((items: DmLine[]) => {
    if (!Array.isArray(items) || !items.length) return;
    lastId.current = Math.max(lastId.current, ...items.map((i) => i.id));
    setLines((old) => {
      const seen = new Set((old ?? []).map((l) => l.id));
      return [...(old ?? []), ...items.filter((i) => !seen.has(i.id))];
    });
  }, []);

  const poll = useCallback(async () => {
    try {
      const r = await api.botDm(bot, lastId.current);
      merge(r.items);
      setLines((old) => old ?? []);
      setPending(!!r.pending);
    } catch (e) {
      setError(errorText(e));
      setLines((old) => old ?? []);
    }
  }, [bot, merge]);

  useEffect(() => {
    void poll();
    const t = setInterval(() => void poll(), POLL_MS);
    return () => clearInterval(t);
  }, [poll]);

  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines?.length]);

  const send = async () => {
    const t = text.trim();
    if (!t || pending) return;
    setError(null);
    try {
      const r = await api.sendBotDm(bot, t);
      setText("");
      merge(r.items);
      setPending(true);
    } catch (e) {
      setError(`보내지 못함: ${errorText(e)}`);
    }
  };

  return (
    <div className="dm-body" data-testid="bot-dm">
      <p className="hint">
        방을 만들지 않고 {bot} 에게만 보냅니다(Claude 는 끼지 않음). 답은 이 창에 들어오고, 창을 닫아도 남아 있어 다음에
        열면 보입니다. 답이 오기까지 1~3분 걸릴 수 있습니다.
      </p>
      {lines === null ? (
        <p className="muted">불러오는 중…</p>
      ) : lines.length === 0 ? (
        <p className="muted">아직 주고받은 글이 없습니다</p>
      ) : (
        <ul className="dm-lines" ref={listRef}>
          {lines.map((l) => (
            <li key={l.id} className={`dm-line ${l.role}`}>
              <span className="dm-who">{who(l.role, bot)}</span>
              <div className="dm-text">
                {l.text}
                {l.files && l.files.length > 0 && <FileList files={l.files} />}
                <div className="dm-at">{absolute(l.created_at)}</div>
              </div>
            </li>
          ))}
        </ul>
      )}
      {pending && <p className="hint">{bot} 의 답을 기다리는 중… 창을 닫아도 됩니다</p>}
      {error && <p className="hint warn">{error}</p>}
      <textarea
        id="dm-text"
        aria-label={`${bot} 에게 보낼 글`}
        rows={3}
        maxLength={4000}
        value={text}
        placeholder={`${bot} 에게 보낼 글 (Ctrl+Enter 로 보내기)`}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
            e.preventDefault();
            void send();
          }
        }}
      />
      <div>
        <button className="btn small primary" disabled={pending || !text.trim()} onClick={() => void send()}>
          보내기
        </button>
      </div>
    </div>
  );
}
