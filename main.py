import customtkinter as ctk
from PIL import ImageGrab, Image, ImageTk
import tkinter as tk
from tkinter import messagebox, filedialog
import json, os, time, ctypes, threading
from modules.vision_engine import ChessVision
from modules.chess_logic import ChessLogic
from modules.pdf_mode import (
    PDFManager, grid_to_fen, analyze_position_pv,
    save_pgn_exercise, remove_last_pgn_exercise,
    HAS_FITZ, HAS_OCR
)

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except:
    pass

PIECE_CONFIG = {
    'K': ('♔', '#FFFFFF'), 'Q': ('♕', '#FFFFFF'), 'R': ('♖', '#FFFFFF'), 'B': ('♗', '#FFFFFF'),
    'N': ('♘', '#FFFFFF'), 'P': ('♙', '#FFFFFF'),
    'k': ('♚', '#000000'), 'q': ('♛', '#000000'), 'r': ('♜', '#000000'), 'b': ('♝', '#000000'),
    'n': ('♞', '#000000'), 'p': ('♟', '#000000'),
    '': ('', 'black')
}

THEMES = ["", "Tactique", "Mat", "Finale", "Ouverture", "Milieu de jeu",
          "Double menace", "Clouage", "Fourchette", "Enfilade", "Déviation",
          "Surcharge", "Sacrifice", "Zugzwang", "Autre"]

DIFFICULTIES = ["", "Facile", "Moyen", "Difficile", "Expert"]


# ─── CaptureOverlay ──────────────────────────────────────────────────────────

class CaptureOverlay(ctk.CTkToplevel):
    def __init__(self, callback):
        super().__init__()
        self.overrideredirect(True)
        self.attributes("-alpha", 0.3)
        self.attributes("-topmost", True)
        self.canvas = ctk.CTkCanvas(self, bg="grey", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.geometry(f"{self.winfo_screenwidth() * 2}x{self.winfo_screenheight() * 2}+0+0")
        self.start_x = self.start_y = self.rect = None
        self.callback = callback
        self.canvas.bind("<Button-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)

    def on_press(self, e):
        self.start_x, self.start_y = self.winfo_pointerx(), self.winfo_pointery()
        self.rect = self.canvas.create_rectangle(0, 0, 1, 1, outline='red', width=3)

    def on_drag(self, e):
        self.canvas.coords(self.rect, self.start_x - self.winfo_rootx(), self.start_y - self.winfo_rooty(),
                           self.winfo_pointerx() - self.winfo_rootx(), self.winfo_pointery() - self.winfo_rooty())

    def on_release(self, e):
        ex, ey = self.winfo_pointerx(), self.winfo_pointery()
        self.destroy()
        self.callback(min(self.start_x, ex), min(self.start_y, ey), max(self.start_x, ex), max(self.start_y, ey))


# ─── BoardButton ─────────────────────────────────────────────────────────────

class BoardButton(ctk.CTkButton):
    def __init__(self, master, r, c, app):
        super().__init__(master, text="", width=72, height=72, font=("Arial", 44), corner_radius=0)
        self.row, self.col = r, c
        self.piece = ""
        self.app = app
        bg = "#f0d9b5" if (r + c) % 2 == 0 else "#b58863"
        self.configure(fg_color=bg, hover_color="#d5e1ff")
        self.bind("<Button-1>", self.on_left_click)
        self.bind("<ButtonPress-1>", self.start_board_drag)
        self.bind("<Button-3>", self.on_right_click)

    def update_visual(self):
        sym, color = PIECE_CONFIG.get(self.piece, ('', 'black'))
        self.configure(text=sym, text_color=color)

    def on_left_click(self, e):
        p = self.app.selected_piece
        self.piece = p
        self.update_visual()

    def start_board_drag(self, e):
        if self.piece:
            self.app.start_board_drag(self.row, self.col, self.piece, e)

    def on_right_click(self, e):
        if self.piece:
            # Case occupée : inverser la couleur de la pièce présente
            self.piece = self.piece.lower() if self.piece.isupper() else self.piece.upper()
            self.update_visual()
            self.app.cons.insert("end", f"> Couleur inversée → {self.piece}\n")
        elif self.app.selected_piece:
            # Case vide : poser la pièce sélectionnée dans la couleur opposée
            p = self.app.selected_piece
            opposite = p.lower() if p.isupper() else p.upper()
            self.piece = opposite
            self.update_visual()
            self.app.cons.insert("end", f"> Couleur opposée posée → {self.piece}\n")


# ─── PreviewDialog ────────────────────────────────────────────────────────────

class PreviewDialog(ctk.CTkToplevel):
    """Fenêtre de prévisualisation avant export PGN."""

    def __init__(self, parent, fen, turn_label, analysis, book, idx, on_export, on_cancel):
        super().__init__(parent)
        self.title("📋 Prévisualisation de l'exercice")
        self.geometry("730x700")
        self.resizable(True, True)
        self.attributes("-topmost", True)
        self.on_export = on_export
        self.on_cancel = on_cancel
        self.fen = fen
        self.analysis = analysis
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        self.theme_var = ctk.StringVar(value="")
        self.diff_var = ctk.StringVar(value="")
        self.book_var = ctk.StringVar(value=book)
        self.idx_var = ctk.StringVar(value=str(idx))
        self.tags_var = ctk.StringVar(value="")

        self._build(fen, turn_label, analysis)
        self.bind("<Return>", lambda e: self._export())
        self.bind("<Escape>", lambda e: self._cancel())
        self.after(100, self.focus_set)

    def _build(self, fen, turn_label, analysis):
        pad = {"padx": 12, "pady": 4}

        # FEN + trait
        info_frame = ctk.CTkFrame(self, fg_color="#1e1e2e")
        info_frame.pack(fill="x", **pad)
        ctk.CTkLabel(info_frame, text="FEN :", font=("Arial", 11, "bold")).pack(anchor="w", padx=8, pady=(6, 0))
        ctk.CTkLabel(info_frame, text=fen, wraplength=690, font=("Courier", 10),
                     text_color="#a0c0ff").pack(anchor="w", padx=8, pady=(0, 4))
        turn_color = "#2ecc71" if "Blancs" in turn_label else "#e74c3c"
        ctk.CTkLabel(info_frame, text=f"Trait : {turn_label}",
                     font=("Arial", 12, "bold"), text_color=turn_color
                     ).pack(anchor="w", padx=8, pady=(0, 6))

        # Score + PV
        pv_frame = ctk.CTkFrame(self, fg_color="#1a2a1a")
        pv_frame.pack(fill="x", **pad)
        score = analysis.get('score', '?')
        pv_txt = analysis.get('pv_text', '') or "(aucune)"
        err = analysis.get('error')
        if err:
            ctk.CTkLabel(pv_frame, text=f"⚠ Stockfish : {err}",
                         text_color="#e74c3c", wraplength=690).pack(anchor="w", padx=8, pady=4)
        else:
            ctk.CTkLabel(pv_frame, text=f"Score : {score}  |  PV : {pv_txt}",
                         wraplength=690, font=("Arial", 11),
                         text_color="#f1c40f").pack(anchor="w", padx=8, pady=4)

        # Champs éditables
        edit_frame = ctk.CTkFrame(self, fg_color="#252535")
        edit_frame.pack(fill="x", **pad)

        row1 = ctk.CTkFrame(edit_frame, fg_color="transparent")
        row1.pack(fill="x", padx=8, pady=4)
        ctk.CTkLabel(row1, text="Livre :", width=70).pack(side="left")
        ctk.CTkEntry(row1, textvariable=self.book_var, width=280).pack(side="left", padx=4)
        ctk.CTkLabel(row1, text="N° :").pack(side="left", padx=(12, 4))
        ctk.CTkEntry(row1, textvariable=self.idx_var, width=70).pack(side="left")

        row2 = ctk.CTkFrame(edit_frame, fg_color="transparent")
        row2.pack(fill="x", padx=8, pady=4)
        ctk.CTkLabel(row2, text="Thème :", width=70).pack(side="left")
        ctk.CTkOptionMenu(row2, variable=self.theme_var, values=THEMES, width=180).pack(side="left", padx=4)
        ctk.CTkLabel(row2, text="Difficulté :").pack(side="left", padx=(12, 4))
        ctk.CTkOptionMenu(row2, variable=self.diff_var, values=DIFFICULTIES, width=140).pack(side="left")

        row3 = ctk.CTkFrame(edit_frame, fg_color="transparent")
        row3.pack(fill="x", padx=8, pady=4)
        ctk.CTkLabel(row3, text="Tags libres :", width=70).pack(side="left")
        ctk.CTkEntry(row3, textvariable=self.tags_var, width=450,
                     placeholder_text="ex: sacrifice, mat en 3, ...").pack(side="left", padx=4)

        # Aperçu PGN
        ctk.CTkLabel(self, text="Aperçu PGN :", font=("Arial", 11, "bold")).pack(anchor="w", **pad)
        self.pgn_preview = ctk.CTkTextbox(self, height=150, font=("Courier", 10))
        self.pgn_preview.pack(fill="x", **pad)
        self._update_pgn_preview()

        for var in [self.book_var, self.idx_var, self.theme_var, self.diff_var, self.tags_var]:
            var.trace_add("write", lambda *_: self._update_pgn_preview())

        # Boutons
        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(pady=10)
        ctk.CTkButton(btn_frame, text="✅ Exporter  [Entrée]", fg_color="#27ae60",
                      width=210, height=50, font=("Arial", 14, "bold"),
                      command=self._export).pack(side="left", padx=15)
        ctk.CTkButton(btn_frame, text="↩ Annuler  [Échap]", fg_color="#c0392b",
                      width=190, height=50,
                      command=self._cancel).pack(side="left", padx=15)

    def _update_pgn_preview(self):
        import chess, chess.pgn, datetime
        try:
            board = chess.Board(self.fen)
            game = chess.pgn.Game()
            game.setup(board)
            game.headers["Event"] = self.book_var.get()
            game.headers["Site"] = f"Exercice {self.idx_var.get()}"
            game.headers["Date"] = datetime.date.today().strftime("%Y.%m.%d")
            game.headers["Result"] = "*"
            game.headers["SetUp"] = "1"
            game.headers["FEN"] = self.fen
            if self.theme_var.get():
                game.headers["Theme"] = self.theme_var.get()
            if self.diff_var.get():
                game.headers["Difficulty"] = self.diff_var.get()
            if self.tags_var.get():
                game.headers["Tags"] = self.tags_var.get()
            score = self.analysis.get('score', '?')
            game.comment = f"Score: {score}"
            pv_uci = self.analysis.get('pv_uci', [])
            if pv_uci:
                node = game
                tmp = board.copy()
                for uci in pv_uci:
                    try:
                        move = chess.Move.from_uci(uci)
                        node = node.add_variation(move)
                        tmp.push(move)
                    except Exception:
                        break
            txt = str(game)
        except Exception as e:
            txt = f"(Erreur aperçu : {e})"
        self.pgn_preview.delete("1.0", "end")
        self.pgn_preview.insert("1.0", txt)

    def _export(self):
        self.on_export(
            book=self.book_var.get(),
            idx=self.idx_var.get(),
            theme=self.theme_var.get(),
            difficulty=self.diff_var.get(),
            free_tags=self.tags_var.get(),
        )
        self.destroy()

    def _cancel(self):
        self.on_cancel()
        self.destroy()


# ─── PDFPanel ─────────────────────────────────────────────────────────────────

class PDFPanel:
    CANVAS_W = 600
    CANVAS_H = 760

    def __init__(self, parent_frame, app):
        self.app = app
        self.pdf = PDFManager()
        self.frame = ctk.CTkFrame(parent_frame, fg_color="#111122")
        self._page_img = None
        self._tk_img = None
        self._sel_rect = None
        self._sel_start = None
        self._sel_box = None
        self._ox = self._oy = 0
        self._ratio = 1.0
        self._build()

    def _build(self):
        f = self.frame

        # Navigation bar
        nav = ctk.CTkFrame(f, fg_color="#1a1a2e")
        nav.pack(fill="x", padx=5, pady=4)

        self.btn_prev = ctk.CTkButton(nav, text="◀", width=36, height=32,
                                       command=self.prev_page, state="disabled")
        self.btn_prev.pack(side="left", padx=2)

        self.page_var = ctk.StringVar(value="1")
        self.page_entry = ctk.CTkEntry(nav, textvariable=self.page_var, width=55, height=32)
        self.page_entry.pack(side="left", padx=2)
        self.page_entry.bind("<Return>", lambda e: self.goto_page())

        self.lbl_total = ctk.CTkLabel(nav, text="/ 0")
        self.lbl_total.pack(side="left", padx=2)

        self.btn_next = ctk.CTkButton(nav, text="▶", width=36, height=32,
                                       command=self.next_page, state="disabled")
        self.btn_next.pack(side="left", padx=2)

        ctk.CTkLabel(nav, text="  ✂ Tracez le diagramme",
                     font=("Arial", 11), text_color="#aaaacc").pack(side="left", padx=8)

        # Bouton T + label trait OCR (à droite)
        ctk.CTkButton(nav, text="T", width=32, height=32, fg_color="#8e44ad",
                      command=self.toggle_turn,
                      font=("Arial", 12, "bold")).pack(side="right", padx=2)
        self.lbl_turn_ocr = ctk.CTkLabel(nav, text="Trait: —",
                                          font=("Arial", 11, "bold"), text_color="#f1c40f")
        self.lbl_turn_ocr.pack(side="right", padx=6)

        # Canvas PDF
        self.canvas = tk.Canvas(f, width=self.CANVAS_W, height=self.CANVAS_H,
                                bg="#0d0d1a", cursor="crosshair", highlightthickness=1,
                                highlightbackground="#334")
        self.canvas.pack(padx=5, pady=4)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)

        ctk.CTkLabel(f, text="Tracez un rectangle autour du diagramme puis cliquez 🧠 Analyser",
                     text_color="#445566", font=("Arial", 10)).pack(pady=2)

    def open_pdf(self, path):
        try:
            n = self.pdf.open(path)
            self.lbl_total.configure(text=f"/ {n}")
            self.btn_prev.configure(state="normal")
            self.btn_next.configure(state="normal")
            self.show_page(0)
            self.app.log(f"> PDF ouvert : {os.path.basename(path)} ({n} pages)")
        except Exception as e:
            messagebox.showerror("Erreur PDF", str(e))

    def show_page(self, page_num):
        if not self.pdf.doc:
            return
        page_num = max(0, min(page_num, self.pdf.page_count - 1))
        self.pdf.current_page = page_num
        self.page_var.set(str(page_num + 1))
        self._sel_box = None

        img = self.pdf.get_page_image(page_num, dpi=130)
        if img is None:
            return
        self._page_img = img

        ratio = min(self.CANVAS_W / img.width, self.CANVAS_H / img.height)
        disp_w = int(img.width * ratio)
        disp_h = int(img.height * ratio)
        disp = img.resize((disp_w, disp_h), Image.LANCZOS)
        self._tk_img = ImageTk.PhotoImage(disp)
        self._disp_w = disp_w
        self._disp_h = disp_h
        self._ratio = ratio
        self._ox = (self.CANVAS_W - disp_w) // 2
        self._oy = (self.CANVAS_H - disp_h) // 2

        self.canvas.delete("all")
        self.canvas.create_image(self._ox, self._oy, anchor="nw", image=self._tk_img)

    def prev_page(self):
        self.show_page(self.pdf.current_page - 1)

    def next_page(self):
        self.show_page(self.pdf.current_page + 1)

    def goto_page(self):
        try:
            self.show_page(int(self.page_var.get()) - 1)
        except ValueError:
            pass

    def _on_press(self, event):
        self._sel_start = (event.x, event.y)
        if self._sel_rect:
            self.canvas.delete(self._sel_rect)
        self._sel_rect = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y,
            outline="#00ff88", width=2, dash=(4, 2))

    def _on_drag(self, event):
        if self._sel_start and self._sel_rect:
            x0, y0 = self._sel_start
            self.canvas.coords(self._sel_rect, x0, y0, event.x, event.y)

    def _on_release(self, event):
        if not self._sel_start:
            return
        x0, y0 = self._sel_start
        x1, y1 = event.x, event.y
        self._sel_start = None

        if abs(x1 - x0) < 10 or abs(y1 - y0) < 10:
            return

        # Facteur DPI Windows (le canvas tk travaille en pixels logiques)
        try:
            dpi_scale = self.canvas.winfo_fpixels('1i') / 96.0
        except Exception:
            dpi_scale = 1.0

        # Taille réelle affichée de l'image dans le canvas (en pixels logiques)
        disp_w = self._disp_w / dpi_scale
        disp_h = self._disp_h / dpi_scale
        ox = self._ox / dpi_scale
        oy = self._oy / dpi_scale

        rx0 = (min(x0, x1) - ox) / disp_w
        ry0 = (min(y0, y1) - oy) / disp_h
        rx1 = (max(x0, x1) - ox) / disp_w
        ry1 = (max(y0, y1) - oy) / disp_h
        rx0 = max(0.0, min(1.0, rx0))
        ry0 = max(0.0, min(1.0, ry0))
        rx1 = max(0.0, min(1.0, rx1))
        ry1 = max(0.0, min(1.0, ry1))
        self._sel_box = (rx0, ry0, rx1, ry1)

        self.app.log(f"> Zone : {rx0:.2f},{ry0:.2f} → {rx1:.2f},{ry1:.2f}")
        self._process_selection()

    def _process_selection(self):
        if not self._sel_box or self._page_img is None:
            return
        page_num = self.pdf.current_page
        box = self._sel_box

        crop = self.pdf.crop_region(page_num, box, dpi=130)
        if crop is None:
            self.app.log("> Zone trop petite.")
            return

        tmp_path = "training_data/images/_pdf_tmp.png"
        os.makedirs("training_data/images", exist_ok=True)
        crop_resized = crop.resize((850, 850), Image.LANCZOS)
        crop_resized.save(tmp_path)
        self.app.img_path = tmp_path
        self.app.log("> Diagramme extrait ✓")

        # OCR trait
        turn, conf = self.pdf.ocr_zone_near_diagram(page_num, box)
        if turn:
            self.app.turn.set(turn)
            label = "Blancs" if turn == 'w' else "Noirs"
            color = "#2ecc71" if turn == 'w' else "#e74c3c"
            confstr = "(sûr)" if conf == 'high' else "(?)"
            self.lbl_turn_ocr.configure(text=f"Trait: {label} {confstr}", text_color=color)
            self.app.log(f"> Trait OCR : {label} {confstr}")
        else:
            self.lbl_turn_ocr.configure(text="Trait: incertain ⚠", text_color="#e67e22")
            self.app.log("> Trait non détecté — vérifiez ou appuyez T")

        # YOLO
        self.app.predict_from_ia()

    def toggle_turn(self):
        current = self.app.turn.get()
        new = 'b' if current == 'w' else 'w'
        self.app.turn.set(new)
        label = "Blancs" if new == 'w' else "Noirs"
        color = "#2ecc71" if new == 'w' else "#e74c3c"
        self.lbl_turn_ocr.configure(text=f"Trait: {label} (manuel)", text_color=color)
        self.app.log(f"> Trait → {label}")

    def hide(self):
        self.frame.pack_forget()

    def show(self):
        self.frame.pack(fill="both", expand=True, padx=5, pady=5)


# ─── Application principale ───────────────────────────────────────────────────

class ChessMasterApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.load_config()
        self.vision = ChessVision()
        self.chess = ChessLogic(self.config["stockfish_path"])
        self.selected_piece = "P"
        self.is_saved = False
        self.img_ref = None
        self.img_path = None
        self.drag_preview = None
        self.dragged_piece = None
        self.drag_from_r = None
        self.drag_from_c = None
        self._pdf_mode = False

        self.title("ChessMaster Pro 2026 — IA + PDF + DRAG & DROP")
        self.geometry("1750x1050")
        ctk.set_appearance_mode("dark")

        self.book = ctk.StringVar(value=self.config["last_book"])
        self.idx = ctk.StringVar(value=str(self.config["last_index"]))
        self.turn = ctk.StringVar(value="w")
        self.max_halfmoves = ctk.StringVar(value=str(self.config.get("max_halfmoves", 12)))

        self.setup_ui()
        self.bind("<Key>", self.on_key_press)
        self.chess.stop_engine()  # Stockfish en veille au démarrage
        self.auto_resume()

    def log(self, msg):
        self.cons.insert("end", msg + "\n")
        self.cons.see("end")

    def load_config(self):
        if os.path.exists("config.json"):
            with open("config.json", "r") as f:
                self.config = json.load(f)
        else:
            self.config = {"stockfish_path": "", "last_book": "Livre",
                           "last_index": 1, "max_halfmoves": 12}

    def save_config(self):
        self.config["last_book"] = self.book.get()
        try: self.config["last_index"] = int(self.idx.get())
        except: pass
        try: self.config["max_halfmoves"] = int(self.max_halfmoves.get())
        except: pass
        with open("config.json", "w") as f:
            json.dump(self.config, f, indent=4)

    def auto_resume(self):
        file = f"exports/{self.book.get().replace(' ', '_')}.pgn"
        if os.path.exists(file):
            with open(file, "r") as f:
                c = f.read().count("[Event ")
                self.idx.set(str(c + 1))

    def setup_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Header
        header = ctk.CTkFrame(self)
        header.grid(row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=5)
        ctk.CTkLabel(header, text="LIVRE:").pack(side="left", padx=10)
        ctk.CTkEntry(header, textvariable=self.book, width=350).pack(side="left")
        ctk.CTkLabel(header, text="N°:").pack(side="left", padx=10)
        ctk.CTkEntry(header, textvariable=self.idx, width=80).pack(side="left")
        ctk.CTkLabel(header, text="  Coups max PV (½-coups):").pack(side="left", padx=(20, 4))
        ctk.CTkEntry(header, textvariable=self.max_halfmoves, width=52).pack(side="left")

        # Container
        container = ctk.CTkFrame(self, fg_color="transparent")
        container.grid(row=1, column=0, sticky="nsew", padx=10)
        container.grid_columnconfigure(0, weight=1)
        container.grid_columnconfigure(1, weight=0)
        container.grid_rowconfigure(0, weight=1)

        self.left_col = ctk.CTkFrame(container, fg_color="#1a1a1a")
        self.left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 5))

        # Barre de boutons gauche
        btn_bar = ctk.CTkFrame(self.left_col, fg_color="transparent")
        btn_bar.pack(fill="x", padx=5, pady=5)

        ctk.CTkButton(btn_bar, text="📸 1. CAPTURER", fg_color="#2ecc71", height=50,
                      command=self.cap).pack(side="left", padx=4, fill="x", expand=True)
        ctk.CTkButton(btn_bar, text="🔄 Ré-analyser IA", fg_color="#9b59b6", height=50,
                      command=self.predict_from_ia).pack(side="left", padx=4, fill="x", expand=True)

        pdf_color = "#1a6fa8" if HAS_FITZ else "#555555"
        pdf_txt = "📄 Ouvrir PDF" if HAS_FITZ else "📄 PDF (pip install pymupdf)"
        self.btn_pdf = ctk.CTkButton(btn_bar, text=pdf_txt, fg_color=pdf_color, height=50,
                                     command=self.open_pdf if HAS_FITZ else self._no_fitz)
        self.btn_pdf.pack(side="left", padx=4, fill="x", expand=True)

        # Zone image (mode capture)
        self.img_label = ctk.CTkLabel(self.left_col, text="En attente...", font=("Arial", 14))
        self.img_label.pack(fill="both", expand=True)

        # Panneau PDF (caché initialement)
        self.pdf_panel = PDFPanel(self.left_col, self)

        # Colonne droite
        right = ctk.CTkFrame(container, fg_color="#252525")
        right.grid(row=0, column=1, sticky="nsew", padx=(5, 0))

        pal = ctk.CTkFrame(right, fg_color="#333333")
        pal.pack(pady=3, padx=10, fill="x")
        self.p_btns = {}
        rows_pieces = [['P','N','B','R','Q','K'], ['p','n','b','r','q','k']]
        for i, row in enumerate(rows_pieces):
            f = ctk.CTkFrame(pal, fg_color="transparent")
            f.pack(pady=1)
            for p in row:
                sym, col = PIECE_CONFIG[p]
                b = ctk.CTkButton(f, text=sym, text_color=col, width=44, height=44, font=("Arial", 22),
                                  command=lambda x=p: self.sel_pal(x))
                b.pack(side="left", padx=2)
                b.bind("<ButtonPress-1>", lambda e, piece=p: self.start_palette_drag(e, piece))
                self.p_btns[p] = b
            # Gomme sur la même ligne que les noirs
            if i == 1:
                self.gomme_btn = ctk.CTkButton(f, text="✕", fg_color="#c0392b",
                                               width=44, height=44, font=("Arial", 18, "bold"),
                                               command=lambda: self.sel_pal(""))
                self.gomme_btn.pack(side="left", padx=2)
                self.gomme_btn.bind("<ButtonPress-1>", lambda e: self.start_palette_drag(e, ""))

        self.btn_save = ctk.CTkButton(right, text="💾 2. VALIDER ET SAUVER",
                                      fg_color="#3498db", height=46,
                                      font=("Arial", 15, "bold"), command=self.save)
        self.btn_save.pack(pady=3, padx=20, fill="x")

        self.btn_stockfish = ctk.CTkButton(right, text="🔍 Analyser avec Stockfish",
                                           fg_color="#e67e22", height=36,
                                           font=("Arial", 12, "bold"),
                                           command=self.analyze_with_stockfish)
        self.btn_stockfish.pack(pady=2, padx=20, fill="x")

        # Bouton PDF Analyser (masqué sauf en mode PDF)
        self.btn_pdf_analyze = ctk.CTkButton(right,
                                              text="🧠 PDF → Analyser & Prévisualiser",
                                              fg_color="#8e44ad", height=36,
                                              font=("Arial", 12, "bold"),
                                              command=self.pdf_analyze_and_preview)
        # Ne pas afficher pour l'instant

        self.btn_quick = ctk.CTkButton(right, text="📚 Sauvegarder pour l'IA seulement",
                                       fg_color="#27ae60", height=36,
                                       font=("Arial", 12, "bold"), command=self.quick_save_dataset)
        self.btn_quick.pack(pady=2, padx=20, fill="x")

        self.btn_turn = ctk.CTkButton(right, text="⬜ Blancs au trait",
                                      fg_color="#e8e8e8", text_color="#111111",
                                      hover_color="#cccccc", height=36,
                                      font=("Arial", 13, "bold"),
                                      command=self.toggle_turn_btn)
        self.btn_turn.pack(pady=3, padx=20, fill="x")
        self.turn.trace_add("write", lambda *_: self._refresh_turn_btn())

        # Grille échiquier avec coordonnées
        board_wrap = ctk.CTkFrame(right, fg_color="transparent")
        board_wrap.pack(pady=3, padx=20)

        # Numéros de rang (8..1) à gauche
        rank_col = ctk.CTkFrame(board_wrap, fg_color="transparent", width=16)
        rank_col.pack(side="left", fill="y")
        rank_col.pack_propagate(False)
        for rank_label in ["8","7","6","5","4","3","2","1"]:
            ctk.CTkLabel(rank_col, text=rank_label, width=16, height=72,
                         font=("Arial", 10, "bold"), text_color="#aaaaaa").pack()

        board_right = ctk.CTkFrame(board_wrap, fg_color="transparent")
        board_right.pack(side="left")

        self.grid = []
        gf = ctk.CTkFrame(board_right, bg_color="black", border_width=2)
        gf.pack()
        for r in range(8):
            roww = []
            for c in range(8):
                btn = BoardButton(gf, r, c, self)
                btn.grid(row=r, column=c)
                roww.append(btn)
            self.grid.append(roww)

        # Lettres de colonne (a..h) en bas
        file_row = ctk.CTkFrame(board_right, fg_color="transparent", height=16)
        file_row.pack(fill="x")
        for file_label in ["a","b","c","d","e","f","g","h"]:
            ctk.CTkLabel(file_row, text=file_label, width=72, height=16,
                         font=("Arial", 10, "bold"), text_color="#aaaaaa").pack(side="left")

        footer = ctk.CTkFrame(self, height=60)
        footer.grid(row=2, column=0, sticky="ew", padx=10, pady=5)
        ctk.CTkButton(footer, text="🗑️ ANNULER", fg_color="#c0392b", command=self.undo).pack(side="left", padx=20)
        self.cons = ctk.CTkTextbox(footer, height=50)
        self.cons.pack(side="right", fill="x", expand=True)

        self.select_palette_initial("P")
        self.bind_all("<ButtonRelease-1>", self.finish_drag)

    # ── Drag & Drop ──────────────────────────────────────────────────────────

    def start_palette_drag(self, event, piece):
        self.dragged_piece = piece
        self.drag_from_r = self.drag_from_c = None
        self.drag_preview = ctk.CTkToplevel(self)
        self.drag_preview.overrideredirect(True)
        self.drag_preview.attributes("-topmost", True)
        self.drag_preview.attributes("-alpha", 0.85)
        txt = PIECE_CONFIG[piece][0] if piece else "🗑️"
        color = PIECE_CONFIG[piece][1] if piece else "#e74c3c"
        lbl = ctk.CTkLabel(self.drag_preview, text=txt, font=("Arial", 80 if piece else 60), text_color=color)
        lbl.pack(padx=10, pady=10)
        self.drag_preview.geometry(f"+{event.x_root-40}+{event.y_root-40}")
        self.bind_all("<Motion>", self.update_drag)
        self.bind_all("<ButtonRelease-1>", self.finish_drag)

    def start_board_drag(self, r, c, piece, event):
        self.dragged_piece = piece
        self.drag_from_r = r
        self.drag_from_c = c
        self.drag_preview = ctk.CTkToplevel(self)
        self.drag_preview.overrideredirect(True)
        self.drag_preview.attributes("-topmost", True)
        self.drag_preview.attributes("-alpha", 0.85)
        lbl = ctk.CTkLabel(self.drag_preview, text=PIECE_CONFIG[piece][0],
                           font=("Arial", 80), text_color=PIECE_CONFIG[piece][1])
        lbl.pack(padx=10, pady=10)
        self.drag_preview.geometry(f"+{event.x_root-40}+{event.y_root-40}")
        self.bind_all("<Motion>", self.update_drag)
        self.bind_all("<ButtonRelease-1>", self.finish_drag)

    def update_drag(self, event):
        if self.drag_preview:
            self.drag_preview.geometry(f"+{event.x_root-40}+{event.y_root-40}")

    def finish_drag(self, event):
        if not self.drag_preview: return
        self.drag_preview.destroy()
        self.drag_preview = None
        self.unbind_all("<Motion>")
        self.unbind_all("<ButtonRelease-1>")
        target = self.winfo_containing(event.x_root, event.y_root)
        if isinstance(target, BoardButton):
            if self.drag_from_r is not None:
                if (target.row, target.col) != (self.drag_from_r, self.drag_from_c):
                    target.piece = self.dragged_piece
                    self.grid[self.drag_from_r][self.drag_from_c].piece = ""
                    self.grid[self.drag_from_r][self.drag_from_c].update_visual()
                    target.update_visual()
            else:
                target.piece = self.dragged_piece
                target.update_visual()
        self.dragged_piece = None
        self.drag_from_r = self.drag_from_c = None

    # ── Clavier ──────────────────────────────────────────────────────────────

    def on_key_press(self, event):
        key = event.keysym.upper()
        if key in ["DELETE", "BACKSPACE", "SPACE"]:
            p = ""
        elif key in "PNBRQK":
            p = key
        elif key in "123456":
            p_map = {"1":"p","2":"n","3":"b","4":"r","5":"q","6":"k"}
            p = p_map.get(key, "")
        elif key == "T" and self._pdf_mode:
            self.pdf_panel.toggle_turn()
            return
        else:
            return
        self.sel_pal(p)
        name = "GOMME" if not p else (p if p.isupper() else f"{p.upper()} NOIR")
        self.log(f"> Clavier → {name}")

    # ── Palette ───────────────────────────────────────────────────────────────

    def select_palette_initial(self, p):
        self.selected_piece = p
        for k, b in self.p_btns.items():
            b.configure(border_width=3 if k == p else 0, border_color="#2ecc71")
        self.gomme_btn.configure(border_width=3 if p == "" else 0, border_color="#2ecc71")

    def sel_pal(self, p):
        self.selected_piece = p
        for k, b in self.p_btns.items():
            b.configure(border_width=3 if k == p else 0, border_color="#2ecc71")
        self.gomme_btn.configure(border_width=3 if p == "" else 0, border_color="#2ecc71")

    def toggle_turn_btn(self):
        self.turn.set('b' if self.turn.get() == 'w' else 'w')

    def _refresh_turn_btn(self):
        if self.turn.get() == 'w':
            self.btn_turn.configure(text="⬜ Blancs au trait",
                                    fg_color="#e8e8e8", text_color="#111111",
                                    hover_color="#cccccc")
        else:
            self.btn_turn.configure(text="⬛ Noirs au trait",
                                    fg_color="#222222", text_color="#f0f0f0",
                                    hover_color="#444444")

    def flip_board(self):
        """Retourne l'échiquier (miroir 180°) sans changer la FEN."""
        # Collecter toutes les pièces
        pieces = [[self.grid[r][c].piece for c in range(8)] for r in range(8)]
        # Inverser lignes ET colonnes (rotation 180°)
        for r in range(8):
            for c in range(8):
                self.grid[r][c].piece = pieces[7 - r][7 - c]
                self.grid[r][c].update_visual()
        self.log("> Échiquier retourné ↕")

    # ── Mode capture écran ─────────────────────────────────────────────────

    def cap(self):
        if self._pdf_mode:
            self._exit_pdf_mode()
        self.is_saved = False
        self.btn_save.configure(state="normal",
                                text="💾 2. VALIDER ET SAUVER",
                                fg_color="#3498db")
        self.btn_quick.configure(state="normal",
                                 text="📚 Sauvegarder pour l'IA seulement")
        self.iconify()
        self.after(500, lambda: CaptureOverlay(self.do_cap))

    def auto_snap_board(self):
        if not self.vision.model or not self.img_path: return
        try:
            results = self.vision.model.predict(self.img_path, conf=0.2, verbose=False)
            if not results or not results[0].boxes: return
            min_x = min_y = 1.0
            max_x = max_y = 0.0
            for result in results:
                for box in result.boxes:
                    x1, y1, x2, y2 = box.xyxyn[0]
                    min_x = min(min_x, x1)
                    max_x = max(max_x, x2)
                    min_y = min(min_y, y1)
                    max_y = max(max_y, y2)
            img = Image.open(self.img_path)
            w, h = img.size
            cropped = img.crop((int(min_x*w), int(min_y*h), int(max_x*w), int(max_y*h)))
            cropped = cropped.resize((850, 850), Image.LANCZOS)
            cropped.save(self.img_path)
            self.log("> Plateau recadré auto ✓")
        except: pass

    def do_cap(self, x1, y1, x2, y2):
        if x2 - x1 < 20:
            self.deiconify()
            return
        self.img_path = f"training_data/images/img_{int(time.time())}.png"
        os.makedirs("training_data/images", exist_ok=True)
        shot = ImageGrab.grab(bbox=(x1, y1, x2, y2), all_screens=True)
        shot.save(self.img_path)
        self.auto_snap_board()

        self.img_label.destroy()
        self.img_label = ctk.CTkLabel(self.left_col, text="")
        self.img_label.pack(fill="both", expand=True, padx=20, pady=20)
        img = Image.open(self.img_path)
        self.img_ref = ctk.CTkImage(light_image=img, dark_image=img, size=(850, 850))
        self.img_label.configure(image=self.img_ref)

        for r in range(8):
            for c in range(8):
                self.grid[r][c].piece = ""
                self.grid[r][c].update_visual()
        self.predict_from_ia()
        self.deiconify()

    def predict_from_ia(self):
        if not self.vision.model:
            self.log("> IA : Mode manuel.")
            return
        if not self.img_path or not os.path.exists(self.img_path):
            self.log("> IA : Pas d'image disponible.")
            return
        self.log("> IA : Analyse...")
        results = self.vision.model.predict(self.img_path, conf=0.25, verbose=False)
        mapping_inv = {0:'P',1:'N',2:'B',3:'R',4:'Q',5:'K',6:'p',7:'n',8:'b',9:'r',10:'q',11:'k'}
        board_data = [[("", 0.0) for _ in range(8)] for _ in range(8)]
        for result in results:
            for box in result.boxes:
                conf = float(box.conf[0])
                cls = int(box.cls[0])
                piece = mapping_inv.get(cls, "")
                x1, y1, x2, y2 = box.xyxyn[0]
                col = int((x1+x2)/2 * 8)
                row = int((y1+y2)/2 * 8)
                if 0 <= row < 8 and 0 <= col < 8 and conf > board_data[row][col][1]:
                    board_data[row][col] = (piece, conf)
        found = 0
        for r in range(8):
            for c in range(8):
                piece, conf = board_data[r][c]
                self.grid[r][c].piece = piece
                self.grid[r][c].update_visual()
                if piece and conf < 0.6:
                    self.grid[r][c].configure(border_width=4, border_color="#e74c3c")
                elif piece:
                    self.grid[r][c].configure(border_width=0)
                else:
                    self.grid[r][c].configure(border_width=2, border_color="#f1c40f")
                if piece: found += 1
        self.log(f"> IA : {found} pièces ✓")

    # ── Mode PDF ──────────────────────────────────────────────────────────────

    def _no_fitz(self):
        messagebox.showinfo("Dépendance manquante",
                            "PyMuPDF non installé.\n\npip install pymupdf")

    def open_pdf(self):
        path = filedialog.askopenfilename(
            title="Ouvrir un PDF",
            filetypes=[("Fichiers PDF", "*.pdf"), ("Tous", "*.*")])
        if not path:
            return
        self._enter_pdf_mode()
        self.pdf_panel.open_pdf(path)

    def _enter_pdf_mode(self):
        self._pdf_mode = True
        self.img_label.pack_forget()
        self.pdf_panel.show()
        # Afficher le bouton Analyser devant btn_quick
        self.btn_pdf_analyze.pack(in_=self.btn_quick.master,
                                   pady=3, padx=20, fill="x",
                                   before=self.btn_quick)
        self.btn_pdf.configure(text="❌ Fermer PDF", fg_color="#c0392b",
                                command=self._exit_pdf_mode)
        self.log("> Mode PDF activé")

    def _exit_pdf_mode(self):
        self._pdf_mode = False
        self.pdf_panel.hide()
        self.img_label.pack(fill="both", expand=True)
        self.btn_pdf_analyze.pack_forget()
        self.btn_pdf.configure(text="📄 Ouvrir PDF", fg_color="#1a6fa8",
                                command=self.open_pdf)
        self.log("> Mode PDF désactivé")

    def pdf_analyze_and_preview(self):
        """Construit FEN, lance Stockfish en thread, ouvre la preview."""
        turn = self.turn.get()
        fen, errors = grid_to_fen(self.grid, turn)

        if errors:
            msg = "\n".join(errors)
            if any("manquant" in e or "illégale" in e.lower() for e in errors):
                if not messagebox.askyesno("Position suspecte",
                                           f"Avertissement :\n{msg}\n\nContinuer ?"):
                    return
            else:
                messagebox.showerror("Position invalide",
                                     f"{msg}\n\nCorrigez le plateau avant d'exporter.")
                return

        self.log(f"> FEN : {fen}")
        self.log("> Analyse Stockfish...")

        def run():
            try:
                max_hm = int(self.max_halfmoves.get())
            except ValueError:
                max_hm = 12
            analysis = analyze_position_pv(
                self.config.get("stockfish_path", ""),
                fen, max_halfmoves=max_hm
            )
            self.after(0, lambda: self._show_preview(fen, turn, analysis))

        threading.Thread(target=run, daemon=True).start()

    def _show_preview(self, fen, turn, analysis):
        err = analysis.get('error')
        if err:
            self.log(f"> ⚠ Stockfish : {err}")
            if not messagebox.askyesno("Stockfish indisponible",
                                       f"{err}\n\nExporter sans variante ?"):
                return
        else:
            self.log(f"> Score : {analysis['score']} | {analysis.get('pv_text','')}")

        turn_label = "Blancs" if turn == 'w' else "Noirs"

        def on_export(**kw):
            self._do_pdf_export(fen, turn, analysis, **kw)

        def on_cancel():
            self.log("> Annulé.")

        PreviewDialog(self, fen=fen, turn_label=turn_label, analysis=analysis,
                      book=self.book.get(), idx=self.idx.get(),
                      on_export=on_export, on_cancel=on_cancel)

    def _do_pdf_export(self, fen, turn, analysis, book, idx, theme, difficulty, free_tags):
        try:
            num = int(idx)
        except ValueError:
            num = int(self.idx.get())

        filename, _ = save_pgn_exercise(
            book_name=book,
            exercise_num=num,
            fen=fen,
            turn=turn,
            pv_analysis=analysis,
            tags_extra={},
            theme=theme,
            difficulty=difficulty,
            free_tags=free_tags,
        )
        self.book.set(book)
        self.idx.set(str(num + 1))
        self.is_saved = True
        self.save_config()
        self.log(f"> ✅ Exercice {num} → {filename}")

    # ── Sauvegarde capture écran (comportement original) ─────────────────────

    def analyze_with_stockfish(self):
        """Démarre Stockfish et analyse la position courante en thread dédié."""
        turn = self.turn.get()
        fen, errors = grid_to_fen(self.grid, turn)

        if errors and any("manquant" in e for e in errors):
            messagebox.showerror("Position invalide", "\n".join(errors))
            return

        self.btn_stockfish.configure(state="disabled", text="⏳ Analyse en cours...")
        self.log("> Stockfish : démarrage...")

        def run():
            try:
                if not self.chess.start_engine():
                    self.after(0, lambda: self.log("> ⚠ Stockfish indisponible."))
                    return
                try:
                    score, best = self.chess.analyze_position(fen)
                    result_text = f"Score: {score:.2f} | Meilleur coup: {best}"
                except Exception as e:
                    result_text = f"Erreur Stockfish : {e}"
                finally:
                    self.chess.stop_engine()
                self.after(0, lambda: self.log(f"> Stockfish → {result_text}"))
            finally:
                self.after(0, lambda: self.btn_stockfish.configure(
                    state="normal", text="🔍 Analyser avec Stockfish"))

        threading.Thread(target=run, daemon=True).start()

    def save(self):
        if self.is_saved: return
        turn = self.turn.get()
        fen, errors = grid_to_fen(self.grid, turn)

        if errors and any("manquant" in e for e in errors):
            messagebox.showerror("Position invalide", "\n".join(errors))
            return

        # Stockfish n'est pas lancé ici — utiliser "Analyser avec Stockfish" séparément
        analysis_text = "Pas d'analyse (utilisez le bouton Stockfish)."

        i = int(self.idx.get())
        self.chess.save_to_pgn(fen, self.book.get(), i, analysis_text)
        if self.img_path:
            self.vision.save_label(self.img_path, self.grid)
        self.is_saved = True
        self.btn_save.configure(text="✅ Sauvegardé !", fg_color="#2ecc71", state="disabled")
        self.btn_quick.configure(state="disabled")
        self.idx.set(str(i + 1))
        self.save_config()
        self.log(f"> Exercice {i} sauvegardé | {analysis_text}")

    def quick_save_dataset(self):
        if self.is_saved: return
        i = int(self.idx.get())
        self.vision.save_label(self.img_path, self.grid)
        self.is_saved = True
        self.btn_quick.configure(text="✅ Dataset OK", fg_color="#2ecc71")
        self.btn_save.configure(state="disabled")
        self.idx.set(str(i + 1))
        self.save_config()
        self.log(f"> Image {i} ajoutée au dataset IA ✓")

    def undo(self):
        if messagebox.askyesno("?", "Annuler le dernier exercice ?"):
            i = max(1, int(self.idx.get()) - 1)
            self.idx.set(str(i))
            if self._pdf_mode:
                remove_last_pgn_exercise(self.book.get())
            else:
                self.chess.remove_last_game(self.book.get())
            self.save_config()
            self.log(f"> Exercice {i} supprimé.")


if __name__ == "__main__":
    app = ChessMasterApp()
    app.mainloop()
