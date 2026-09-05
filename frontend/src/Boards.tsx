import { useEffect, useState } from "react";
import { boards, type Board, type BoardDetail } from "./api";
import { Moodboard } from "./Moodboard";

export function Boards() {
  const [list, setList] = useState<Board[] | null>(null);
  const [open, setOpen] = useState<BoardDetail | null>(null);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);

  function refresh() {
    boards.list().then(setList).catch((e) => setError(String(e)));
  }
  useEffect(refresh, []);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    try {
      const b = await boards.create(name.trim());
      setName("");
      const detail = await boards.get(b.id);
      setOpen(detail);
    } catch (err) {
      setError(String(err));
    }
  }

  async function openBoard(id: string) {
    try {
      setOpen(await boards.get(id));
    } catch (err) {
      setError(String(err));
    }
  }

  if (open) {
    return (
      <Moodboard
        board={open}
        onBack={() => {
          setOpen(null);
          refresh();
        }}
      />
    );
  }

  return (
    <div className="card">
      <h1>Moodboards</h1>
      <p className="sub">Arrange what you've collected. Images and text records both.</p>

      {error && <div className="banner error" style={{ marginBottom: 16 }}>{error}</div>}

      <form onSubmit={create} className="row" style={{ marginBottom: 20 }}>
        <input
          placeholder="New board name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          style={{ maxWidth: 300 }}
        />
        <button className="primary" type="submit" disabled={!name.trim()}>Create</button>
      </form>

      {list === null && <div className="status"><span className="spinner" /><span>Loading…</span></div>}
      {list?.length === 0 && <div className="empty">No boards yet — create one above.</div>}

      {list && list.length > 0 && (
        <table className="list">
          <thead><tr><th>Board</th><th>Items</th><th /></tr></thead>
          <tbody>
            {list.map((b) => (
              <tr key={b.id}>
                <td>{b.name}</td>
                <td className="mono">{b.item_count ?? 0}</td>
                <td style={{ textAlign: "right" }}>
                  <button className="ghost" onClick={() => openBoard(b.id)}>Open</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
