"""Compact treemap canvas for scan results (v2.13.0 — proposal §2.1).

Answers "where is the space" at a glance: the top scan groups become
proportional blocks (slice-and-dice layout — small, dependency-free,
good enough for ≤ 12 blocks). Clicking a block fires the caller's
on_pick(label) callback.
"""
import tkinter as tk


class Treemap(tk.Canvas):
    def __init__(self, parent, items, on_pick=None, height=120, **kw):
        """items: [(label, bytes, tooltip?)] — biggest first preferred."""
        super().__init__(parent, height=height, highlightthickness=0,
                         bg=kw.pop("bg", "#ffffff"), **kw)
        self._items = list(items)
        self._on_pick = on_pick
        self._rects = []
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda _e: self._status(""))
        self._status_id = None

    # ------------------------- layout -------------------------
    def _layout(self, items, x, y, w, h, horizontal=True):
        """Slice-and-dice: first (largest) item gets the full slice."""
        if not items:
            return []
        out = []
        total = sum(s for _l, s, _t in items) or 1
        if horizontal:
            cx = x
            for label, size, tip in items:
                sw = int(w * size / total)
                out.append((label, tip, cx, y, sw, h))
                cx += sw
        else:
            cy = y
            for label, size, tip in items:
                sh = int(h * size / total)
                out.append((label, tip, x, cy, w, sh))
                cy += sh
        return out

    def _draw(self):
        self.delete("all")
        self._rects = []
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 40 or h < 30 or not self._items:
            self.create_text(w // 2, h // 2, text="",
                             fill="#5a6b87")
            return
        # Two-pass: 55% width for the largest block, rest stacked to
        # the right — keeps the dominant group readable.
        items = sorted(self._items, key=lambda it: -it[1])
        total = sum(s for _l, s, _t in items) or 1
        first = items[0]
        rest = items[1:]
        fw = max(60, int(w * (first[1] / total)))
        blocks = [(first[0], first[2], 0, 0, fw, h)]
        if rest:
            blocks += self._layout(rest, fw, 0, w - fw, h,
                                   horizontal=False)
        palette = ("#2b63e8", "#3d7eff", "#5a8df5", "#0e9f6e",
                   "#d98a1f", "#7c5cd6", "#3884c9", "#6aa84f",
                   "#b45309", "#4f6bed", "#0d9488", "#9333ea")
        for i, (label, tip, x, y, bw, bh) in enumerate(blocks):
            if bw <= 2 or bh <= 2:
                continue
            color = palette[i % len(palette)]
            rid = self.create_rectangle(x, y, x + bw - 2, y + bh - 2,
                                        fill=color, outline="#ffffff",
                                        width=1)
            lid = None
            if bw > 74 and bh > 26:
                text = label if len(label) <= max(8, bw // 8) else \
                    label[:max(6, bw // 8 - 1)] + "…"
                lid = self.create_text(
                    x + bw // 2, y + bh // 2, text=text,
                    fill="#ffffff",
                    font=("Segoe UI", 9, "bold"))
            self._rects.append((rid, lid, label, tip or label,
                                (x, y, x + bw - 2, y + bh - 2)))

    # ------------------------- interaction -------------------------
    def _hit(self, event):
        for rid, _lid, label, tip, (x0, y0, x1, y1) in self._rects:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                return rid, label, tip
        return None, None, None

    def _hover(self, event):
        _rid, label, tip = self._hit(event)
        self._status(f"{label} — {tip}" if tip and label != tip
                     else (tip or label or ""))

    def _status(self, text):
        if self._status_id:
            try:
                self.delete(self._status_id)
            except Exception:  # noqa: BLE001
                pass
        if text:
            self._status_id = self.create_text(
                6, self.winfo_height() - 9, anchor="w", text=text,
                fill="#16203a", font=("Segoe UI", 8))

    def _click(self, event):
        _rid, label, _tip = self._hit(event)
        if label and self._on_pick:
            try:
                self._on_pick(label)
            except Exception:  # noqa: BLE001
                pass
