/* Shared API helpers for the SC2 Agent live cockpit. */

let session = "";
let latestPoll = 0;
export function activeSession() { return session; }

export async function fetchJSON(url, options = {}) {
  // A hung cockpit request must fail instead of piling up behind the 1s poll (Q5).
  const controller = new AbortController();
  const sentFrom = session;
  const poll = url === "/api/live" || url === "/api/state" ? ++latestPoll : 0;
  const headers = new Headers(options.headers || {});
  if (options.method === "POST" && session) {
    if (!headers.has("X-SC2-Session")) headers.set("X-SC2-Session", session);
    if (!headers.has("X-SC2-Request") && globalThis.crypto?.randomUUID) headers.set("X-SC2-Request", crypto.randomUUID());
  }
  const timeout = setTimeout(() => controller.abort(), options.method === "POST" ? 35000 : 5000);
  try {
    const res = await fetch(url, { ...options, headers, signal: options.signal || controller.signal });
    if (res.status === 409) throw new Error((await res.json()).error || "对局已变化，请刷新后再试。");
    if (!res.ok) throw new Error(`${url} -> ${res.status}`);
    const body = await res.json();
    if (poll && poll !== latestPoll) throw new Error("已收到更新的状态请求，丢弃旧快照。");
    if (options.method === "POST" && sentFrom !== session && !url.startsWith("/api/game/")) {
      throw new Error("对局已变化，旧回复已丢弃。");
    }
    if (poll) {
      const snapshot = url === "/api/live" ? body.state : body;
      const next = snapshot?.running === false ? "" : snapshot?.session_id || "";
      if (next !== session) {
        session = next;
        window.dispatchEvent(new Event("sc2-session-change"));
      }
      if (snapshot?.review_events) window.dispatchEvent(new CustomEvent("sc2-review", {detail: snapshot}));
    }
    if (body?.advice_id && session && sentFrom === session) {
      window.dispatchEvent(new CustomEvent("sc2-advice", {detail:body.advice_id}));
    }
    if (body?.memory_cleared) window.dispatchEvent(new Event("sc2-memory-clear"));
    if (poll && session && (url === "/api/live" ? body.state : body)?.mission) {
      const task = (url === "/api/live" ? body.state : body).mission;
      if (task.session_id === session) window.dispatchEvent(new CustomEvent("sc2-mission", {detail: task}));
    }
    if (body?.plan?.mission && body.plan.session_id === session) {
      window.dispatchEvent(new CustomEvent("sc2-plan-preview", {detail: body}));
    }
    return body;
  } finally {
    clearTimeout(timeout);
  }
}
