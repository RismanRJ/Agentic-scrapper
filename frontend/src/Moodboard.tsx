import { useCallback, useEffect, useRef, useState } from "react";
import * as fabric from "fabric";
import { jsPDF } from "jspdf";
import { boards, type BoardDetail, type Item, type LayoutItem } from "./api";

const TILE = 190;
// The canvas starts at the old fixed size and grows to fit its content.
const MIN_CANVAS_W = 1060;
const MIN_CANVAS_H = 720;
const CANVAS_PAD = 60;
const GAP = 18;
const PER_ROW = 5;
const AUTOSAVE_MS = 1200;

// Every fabric object carries its item id so a canvas selection can be
// mapped back to the record it came from.
type Tagged = fabric.Object & { itemId?: string };

export function Moodboard({ board, onBack }: { board: BoardDetail; onBack: () => void }) {
  const canvasEl = useRef<HTMLCanvasElement | null>(null);
  const canvas = useRef<fabric.Canvas | null>(null);
  const saveTimer = useRef<number | null>(null);

  const [pool, setPool] = useState<Item[]>([]);
  const [selected, setSelected] = useState<Item | null>(null);
  const [status, setStatus] = useState<string>("");
  const [drawerOpen, setDrawerOpen] = useState(false);
  // Item metadata isn't on the fabric object, so keep a lookup beside it.
  const itemsById = useRef<Map<string, Item>>(new Map());

  const scheduleSave = useCallback(() => {
    if (saveTimer.current) window.clearTimeout(saveTimer.current);
    setStatus("unsaved changes");
    saveTimer.current = window.setTimeout(async () => {
      const c = canvas.current;
      if (!c) return;
      const layout: LayoutItem[] = c.getObjects().map((o, i) => {
        const t = o as Tagged;
        return {
          item_id: t.itemId!,
          x: o.left ?? 0,
          y: o.top ?? 0,
          scale: o.scaleX ?? 1,
          rotation: o.angle ?? 0,
          z_index: i,
        };
      });
      try {
        await boards.saveLayout(board.id, layout);
        setStatus("saved");
      } catch {
        setStatus("could not save");
      }
    }, AUTOSAVE_MS);
  }, [board.id]);

  // Build the canvas once; item changes are applied imperatively because
  // fabric owns its own scene graph and re-creating it would drop selection
  // and undo any in-flight drag.
  useEffect(() => {
    if (!canvasEl.current) return;
    const c = new fabric.Canvas(canvasEl.current, {
      backgroundColor: "#0e121b",
      preserveObjectStacking: true,
    });
    canvas.current = c;

    const sync = () => {
      const active = c.getActiveObject() as Tagged | undefined;
      setSelected(active?.itemId ? itemsById.current.get(active.itemId) ?? null : null);
    };
    c.on("selection:created", sync);
    c.on("selection:updated", sync);
    c.on("selection:cleared", () => setSelected(null));
    c.on("object:modified", () => {
      fitToContent(c);
      scheduleSave();
    });

    board.items.forEach((item) => void addToCanvas(c, item, item.x, item.y, item));
    board.items.forEach((i) => itemsById.current.set(i.id, i));

    return () => {
      if (saveTimer.current) window.clearTimeout(saveTimer.current);
      void c.dispose();
      canvas.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [board.id]);

  useEffect(() => {
    boards.listItems().then(setPool).catch(() => undefined);
  }, []);

  async function add(item: Item) {
    const c = canvas.current;
    if (!c) return;
    if (c.getObjects().some((o) => (o as Tagged).itemId === item.id)) return;

    const n = c.getObjects().length;
    const x = 40 + (n % PER_ROW) * (TILE + GAP);
    const y = 40 + Math.floor(n / PER_ROW) * (TILE + GAP);
    itemsById.current.set(item.id, item);
    await addToCanvas(c, item, x, y, item);
    scheduleSave();
  }

  function removeSelected() {
    const c = canvas.current;
    if (!c) return;
    c.getActiveObjects().forEach((o) => c.remove(o));
    c.discardActiveObject();
    fitToContent(c);
    c.requestRenderAll();
    setSelected(null);
    scheduleSave();
  }

  // Reorders tiles into a grid by similarity, so like sits next to like.
  async function arrangeBySimilarity() {
    const c = canvas.current;
    if (!c) return;
    setStatus("arranging…");
    try {
      const { order } = await boards.arrange(board.id);
      const rank = new Map(order.map((id, i) => [id, i]));
      const objects = [...c.getObjects()].sort(
        (a, b) =>
          (rank.get((a as Tagged).itemId!) ?? 1e9) - (rank.get((b as Tagged).itemId!) ?? 1e9)
      );
      objects.forEach((o, i) => {
        o.set({
          left: 40 + (i % PER_ROW) * (TILE + GAP),
          top: 40 + Math.floor(i / PER_ROW) * (TILE + GAP),
          angle: 0,
        });
        o.setCoords();
      });
      fitToContent(c);
      c.requestRenderAll();
      scheduleSave();
      setStatus("arranged by similarity");
    } catch {
      setStatus("could not arrange");
    }
  }

  function exportPNG() {
    const c = canvas.current;
    if (!c) return;
    download(c.toDataURL({ format: "png", multiplier: 2 }), `${board.name}.png`);
  }

  function exportPDF() {
    const c = canvas.current;
    if (!c) return;
    const data = c.toDataURL({ format: "png", multiplier: 2 });
    const w = c.getWidth();
    const h = c.getHeight();
    const pdf = new jsPDF({ orientation: w > h ? "landscape" : "portrait", unit: "px", format: [w, h] });
    pdf.addImage(data, "PNG", 0, 0, w, h);
    pdf.save(`${board.name}.pdf`);
  }

  return (
    <div>
      <div className="spread" style={{ marginBottom: 16 }}>
        <div className="row">
          <button className="ghost" onClick={onBack}>← Boards</button>
          <h2 style={{ margin: 0 }}>{board.name}</h2>
          {status && <span className="mono">{status}</span>}
        </div>
        <div className="row">
          <button className="ghost" onClick={() => setDrawerOpen((v) => !v)}>
            {drawerOpen ? "Hide items" : "Add items"}
          </button>
          <button className="ghost" onClick={arrangeBySimilarity}>Arrange by similarity</button>
          <button className="ghost" onClick={removeSelected} disabled={!selected}>Remove</button>
          <button className="ghost" onClick={exportPNG}>PNG</button>
          <button className="primary" onClick={exportPDF}>PDF</button>
        </div>
      </div>

      <div className="board-layout">
        <div className="canvas-wrap">
          <canvas ref={canvasEl} width={MIN_CANVAS_W} height={MIN_CANVAS_H} />
        </div>

        {selected && (
          <aside className="card inspector">
            <h2>Details</h2>
            {selected.image_url && (
              <img src={selected.image_url} alt="" className="inspector-img" />
            )}
            {Object.entries(selected.fields).map(([k, v]) => (
              <div key={k} style={{ marginBottom: 9 }}>
                <div className="k">{k}</div>
                <div className="v">{String(v)}</div>
              </div>
            ))}
            {selected.palette && selected.palette.length > 0 && (
              <>
                <div className="k" style={{ marginTop: 12 }}>palette</div>
                <div className="swatches">
                  {selected.palette.map((hex) => (
                    <span key={hex} className="swatch" style={{ background: hex }} title={hex} />
                  ))}
                </div>
              </>
            )}
            {selected.source_url && (
              <a className="mono src" href={selected.source_url} target="_blank" rel="noreferrer">
                view source ↗
              </a>
            )}
          </aside>
        )}
      </div>

      {drawerOpen && (
        <div className="card" style={{ marginTop: 16 }}>
          <h2>Your items</h2>
          <p className="sub">Click to place on the board.</p>
          {pool.length === 0 ? (
            <div className="empty">Nothing scraped yet — run a connector first.</div>
          ) : (
            <div className="grid">
              {pool.map((item) => (
                <button key={item.id} className="item pick" onClick={() => add(item)}>
                  <div className="thumb">
                    {item.image_url ? (
                      <img src={item.image_url} alt="" loading="lazy" />
                    ) : (
                      <span className="none">text</span>
                    )}
                  </div>
                  <div className="body">
                    <div className="v">{firstValue(item.fields)}</div>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// A record without an image still belongs on a moodboard — since Phase 7
// items are a bag of fields, so text records render as cards rather than
// being silently undisplayable.
async function addToCanvas(c: fabric.Canvas, item: Item, x: number, y: number, meta: Item) {
  let obj: Tagged;

  if (item.image_url) {
    try {
      const img = await fabric.FabricImage.fromURL(item.image_url, { crossOrigin: "anonymous" });
      const scale = TILE / Math.max(img.width ?? TILE, img.height ?? TILE);
      img.set({ left: x, top: y, scaleX: scale, scaleY: scale });
      obj = img as Tagged;
    } catch {
      obj = textCard(item, x, y);
    }
  } else {
    obj = textCard(item, x, y);
  }

  obj.itemId = meta.id;
  if (item.scale && item.scale !== 1) obj.set({ scaleX: item.scale, scaleY: item.scale });
  if (item.rotation) obj.set({ angle: item.rotation });
  c.add(obj);
  fitToContent(c);
  c.requestRenderAll();
  return obj;
}

// A fabric canvas is exactly as big as its element, and anything placed
// past that edge is not clipped — it simply isn't there. A board of fifty
// records is several screens tall, so most of it was unreachable and the
// wrapper's overflow had nothing to scroll. Grow the element to hold what
// it contains, and scrolling follows for free.
export function fitToContent(c: fabric.Canvas) {
  let width = MIN_CANVAS_W;
  let height = MIN_CANVAS_H;

  for (const obj of c.getObjects()) {
    const r = obj.getBoundingRect();
    width = Math.max(width, r.left + r.width + CANVAS_PAD);
    height = Math.max(height, r.top + r.height + CANVAS_PAD);
  }

  if (Math.ceil(width) !== c.getWidth() || Math.ceil(height) !== c.getHeight()) {
    c.setDimensions({ width: Math.ceil(width), height: Math.ceil(height) });
  }
}

function textCard(item: Item, x: number, y: number): Tagged {
  const text = Object.entries(item.fields)
    .slice(0, 4)
    .map(([k, v]) => `${k}: ${truncate(String(v), 46)}`)
    .join("\n");

  const rect = new fabric.Rect({
    width: TILE, height: TILE, rx: 10, ry: 10,
    fill: "#1b2130", stroke: "#2b3446", strokeWidth: 1,
  });
  const label = new fabric.Textbox(text || "(empty record)", {
    width: TILE - 24, fontSize: 12, fill: "#dfe6f2", left: 12, top: 14,
    fontFamily: "ui-sans-serif, system-ui, sans-serif", lineHeight: 1.35,
  });
  return new fabric.Group([rect, label], { left: x, top: y }) as Tagged;
}

function truncate(s: string, n: number) {
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
}

function firstValue(fields: Record<string, string>) {
  const v = Object.values(fields)[0];
  return v ? truncate(String(v), 42) : "(empty)";
}

function download(dataUrl: string, filename: string) {
  const a = document.createElement("a");
  a.href = dataUrl;
  a.download = filename;
  a.click();
}
