// In-app notifications: a bell, a count, a list.
//
// Polled rather than pushed. A websocket for "your scrape finished" would
// be real infrastructure — connection lifecycle, reconnects, auth on the
// socket — to deliver an event that happens a few times a day and is not
// time-critical. A poll while the tab is open is the honest size of this
// problem.
import { useCallback, useEffect, useState } from "react";
import { api, type AppNotification } from "./api";

const POLL_MS = 20000;

export function Notifications() {
  const [items, setItems] = useState<AppNotification[]>([]);
  const [open, setOpen] = useState(false);

  const load = useCallback(() => {
    api.notifications().then(setItems).catch(() => undefined);
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, POLL_MS);
    return () => clearInterval(t);
  }, [load]);

  const unread = items.filter((n) => !n.read_at).length;

  async function toggle() {
    const next = !open;
    setOpen(next);
    // Opening the list is reading it — leaving them unread after they've
    // been shown would make the count meaningless.
    if (next && unread > 0) {
      await api.markNotificationsRead().catch(() => undefined);
      load();
    }
  }

  return (
    <div className="bell-wrap">
      <button className="ghost bell" onClick={toggle} aria-label="Notifications">
        🔔{unread > 0 && <span className="badge">{unread}</span>}
      </button>

      {open && (
        <div className="card notif-panel">
          <h2>Notifications</h2>
          {items.length === 0 ? (
            <div className="empty">
              Nothing yet. Turn on “notify me” in a connector's settings.
            </div>
          ) : (
            items.map((n) => (
              <div key={n.id} className="notif">
                <div className="v">{n.title}</div>
                {n.body && <div className="sub">{n.body}</div>}
                <div className="sub mono">{new Date(n.created_at).toLocaleString()}</div>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
