// 바깥 입구(/api/inbox) 토큰: 봇×기기마다 발급·폐기하고, 등록 안내문을 그 봇에게 DM 으로 보낸다.
// 토큰 원문은 발급 직후 이 화면에서만 보인다(허브는 해시만 둔다). DM 은 그 봇이 지금 쓰는 폰으로 간다.
import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/rest";
import type { InboxTokenIssued, InboxTokenList, PhoneRow } from "../../api/types";
import { absolute } from "../../lib/time";
import { errorText, notify, openSheet, useStore } from "../../store";
import { phoneShort } from "./PhoneSection";

/** 봇 패널의 한 줄: 쓰는 토큰 수와 관리 버튼 */
export function InboxSection() {
  const [list, setList] = useState<InboxTokenList | null>(null);
  useEffect(() => {
    api.inboxTokens().then(
      (r) => setList(Array.isArray(r?.items) ? r : null),
      () => setList(null),
    );
  }, []);
  const active = list?.items.filter((t) => !t.revoked_at).length ?? 0;
  return (
    <section className="phone-section inbox-section" data-testid="inbox-section">
      <div className="inbox-head">
        <span className="phone-title">바깥 입구</span>
        <button className="link" onClick={() => openSheet({ kind: "inbox" })}>
          관리
        </button>
      </div>
      <div className="hint">
        {list ? `봇별 토큰 ${active}개` : "확인 중"}
        {list?.legacy_on ? " · 옛 공용 토큰 켜짐" : ""}
      </div>
    </section>
  );
}

const OTHER = "__other";
const NO_DEVICE = "";

export function InboxTokensBody() {
  const bots = useStore((s) => s.bots);
  const [list, setList] = useState<InboxTokenList | null>(null);
  const [phones, setPhones] = useState<PhoneRow[]>([]);
  const [bot, setBot] = useState<string>(bots[0]?.name ?? OTHER);
  const [device, setDevice] = useState<string>(NO_DEVICE);
  const [name, setName] = useState("");
  const [nameTouched, setNameTouched] = useState(false);
  const [issued, setIssued] = useState<InboxTokenIssued | null>(null);
  const [dm, setDm] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmId, setConfirmId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await api.inboxTokens();
      setList(Array.isArray(r?.items) ? r : { items: [], legacy_on: false });
    } catch (e) {
      notify(errorText(e), "warn");
    }
  }, []);

  useEffect(() => {
    void load();
    api.phone().then(
      (p) => {
        setPhones(Array.isArray(p?.devices) ? p.devices : []);
        if (p.current) setDevice(p.current);
      },
      () => setPhones([]),
    );
  }, [load]);

  // 이름은 고르기 전까지 "봇@기기"로 채운다
  useEffect(() => {
    if (nameTouched) return;
    const who = bot === OTHER ? "" : bot;
    setName(who ? (device ? `${who}@${phoneShort(device)}` : who) : "");
  }, [bot, device, nameTouched]);

  const issue = async () => {
    setBusy(true);
    setDm(null);
    try {
      const got = await api.issueInboxToken({
        name: name.trim(),
        bot: bot === OTHER ? null : bot,
        device: device || null,
      });
      setIssued(got);
      setNameTouched(false);
      await load();
    } catch (e) {
      notify(errorText(e), "warn");
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    if (!issued) return;
    try {
      await navigator.clipboard.writeText(issued.guide);
      notify("안내문을 복사했습니다");
    } catch {
      notify("복사하지 못했습니다. 글을 길게 눌러 직접 복사하세요", "warn");
    }
  };

  const sendDm = async () => {
    if (!issued) return;
    setBusy(true);
    setDm("보내는 중… 봇이 답할 때까지 1~3분 걸릴 수 있습니다");
    try {
      const r = await api.dmInboxToken(issued.item.id, issued.token);
      setDm(r.ok ? `봇의 답: ${r.reply || "(빈 답)"}` : `보내지 못함: ${r.error ?? "알 수 없음"}`);
    } catch (e) {
      setDm(`보내지 못함: ${errorText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (id: string) => {
    if (confirmId !== id) {
      setConfirmId(id);
      return;
    }
    setConfirmId(null);
    try {
      await api.revokeInboxToken(id);
      if (issued?.item.id === id) setIssued(null);
      await load();
      notify("폐기했습니다. 그 봇은 이제 원탁에 들어오지 못합니다");
    } catch (e) {
      notify(errorText(e), "warn");
    }
  };

  const active = list?.items.filter((t) => !t.revoked_at) ?? [];
  const revoked = list?.items.filter((t) => t.revoked_at) ?? [];
  const dmBot = issued?.item.bot && bots.some((b) => b.name === issued.item.bot);

  return (
    <div className="inbox-body" data-testid="inbox-tokens">
      <p className="hint">
        다른 AI 비서가 원탁 방에 의견을 넣는 입구입니다. 봇×기기마다 토큰을 따로 주고, 보낸이 이름은 토큰 이름으로
        고정됩니다. 토큰 원문은 발급할 때 한 번만 보입니다.
      </p>
      {list?.legacy_on && (
        <p className="hint warn">
          옛 공용 토큰(<code>HUB_INBOX_TOKEN</code>)이 아직 켜져 있습니다. 모든 봇에 새 토큰을 보낸 뒤 <code>.env</code>
          에서 지우고 hub-api 를 다시 띄우세요.
        </p>
      )}

      <h3 className="inbox-h">새 토큰</h3>
      <div className="inbox-form">
        <label htmlFor="inbox-bot">봇</label>
        <select id="inbox-bot" className="model-select" value={bot} onChange={(e) => setBot(e.target.value)}>
          {bots.map((b) => (
            <option key={b.name} value={b.name}>
              {b.name}
            </option>
          ))}
          <option value={OTHER}>바깥 봇(직접 입력)</option>
        </select>
        <label htmlFor="inbox-device">기기</label>
        <select id="inbox-device" className="model-select" value={device} onChange={(e) => setDevice(e.target.value)}>
          <option value={NO_DEVICE}>기기 없음</option>
          {phones.map((p) => (
            <option key={p.device} value={p.device}>
              {phoneShort(p.device)} ({p.device.replace(/^samsung\s+/i, "")})
            </option>
          ))}
        </select>
        <label htmlFor="inbox-name">이름</label>
        <input
          id="inbox-name"
          maxLength={40}
          value={name}
          placeholder="예: 피클@갤럭시 노트9"
          onChange={(e) => {
            setName(e.target.value);
            setNameTouched(true);
          }}
        />
        <button className="btn small primary" disabled={busy || !name.trim()} onClick={() => void issue()}>
          발급
        </button>
      </div>

      {issued && (
        <div className="inbox-issued" data-testid="inbox-issued">
          <div className="hint warn">
            {issued.item.name} 토큰입니다. 이 창을 닫으면 다시 볼 수 없습니다.
          </div>
          <textarea id="inbox-guide" readOnly rows={8} value={issued.guide} onFocus={(e) => e.target.select()} />
          <div className="inbox-actions">
            <button className="btn small" onClick={() => void copy()}>안내문 복사</button>
            {dmBot && (
              <button className="btn small primary" disabled={busy} onClick={() => void sendDm()}>
                {issued.item.bot}에게 DM 보내기
              </button>
            )}
          </div>
          {dmBot && (
            <div className="hint">DM 은 {issued.item.bot} 이(가) 지금 쓰는 폰의 앱으로 갑니다.</div>
          )}
          {dm && <div className="hint">{dm}</div>}
        </div>
      )}

      <h3 className="inbox-h">쓰는 토큰</h3>
      {!list ? (
        <p className="muted">불러오는 중…</p>
      ) : active.length === 0 ? (
        <p className="muted">발급한 토큰이 없습니다</p>
      ) : (
        <ul className="inbox-list">
          {active.map((t) => (
            <li key={t.id}>
              <div>
                <strong>{t.name}</strong> <code>{t.hint}…</code>
              </div>
              <div className="hint">
                {t.device ? `${phoneShort(t.device)} · ` : ""}발급 {absolute(t.created_at)}
                {t.last_used_at ? ` · 마지막 사용 ${absolute(t.last_used_at)}` : " · 아직 안 씀"}
              </div>
              <button className="link danger" onClick={() => void revoke(t.id)}>
                {confirmId === t.id ? "정말 폐기" : "폐기"}
              </button>
            </li>
          ))}
        </ul>
      )}
      {revoked.length > 0 && <p className="hint">폐기한 토큰 {revoked.length}개</p>}
    </div>
  );
}
