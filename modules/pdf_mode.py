"""
pdf_mode.py — Gestion PDF, OCR du trait, analyse Stockfish PV, export PGN enrichi.
Dépendances : PyMuPDF (fitz), pytesseract (optionnel), python-chess
"""

import os
import re
import io
import datetime
import chess
import chess.pgn
import chess.engine

try:
    import fitz  # PyMuPDF
    HAS_FITZ = True
except ImportError:
    HAS_FITZ = False

try:
    import pytesseract
    from PIL import Image as PILImage
    HAS_OCR = True
except ImportError:
    HAS_OCR = False


# ─── OCR : Détection du trait ───────────────────────────────────────────────

# Patterns multilingues pour détecter le trait
_PATTERNS_WHITE = [
    r'white\s*to\s*move', r'blancs?\s*(?:jouent|au\s*trait)',
    r'trait\s*aux?\s*blancs?', r'\bw\b', r'white plays',
]
_PATTERNS_BLACK = [
    r'black\s*to\s*move', r'noirs?\s*(?:jouent|au\s*trait)',
    r'trait\s*aux?\s*noirs?', r'\bb\b', r'black plays',
]

def ocr_detect_turn(pil_image, region=None):
    """
    Tente de détecter le trait via OCR sur pil_image.
    region : (x0, y0, x1, y1) en pixels — zone à OCR (ex: bande sous le diagramme).
    Retourne : ('w', confidence) | ('b', confidence) | (None, 0)
    confidence : 'high' si pattern fort, 'low' sinon
    """
    if not HAS_OCR:
        return None, 0

    try:
        img = pil_image
        if region:
            x0, y0, x1, y1 = region
            img = pil_image.crop((x0, y0, x1, y1))

        text = pytesseract.image_to_string(img, lang='fra+eng').lower().strip()
        if not text:
            return None, 0

        for pat in _PATTERNS_WHITE:
            if re.search(pat, text, re.IGNORECASE):
                return 'w', 'high'
        for pat in _PATTERNS_BLACK:
            if re.search(pat, text, re.IGNORECASE):
                return 'b', 'high'

        # Recherche plus souple (lettre isolée w/b)
        if re.search(r'\bwhite\b|\bblancs?\b', text, re.IGNORECASE):
            return 'w', 'low'
        if re.search(r'\bblack\b|\bnoirs?\b', text, re.IGNORECASE):
            return 'b', 'low'

        return None, 0
    except Exception:
        return None, 0


# ─── PDF Manager ─────────────────────────────────────────────────────────────

class PDFManager:
    def __init__(self):
        self.doc = None
        self.path = None
        self.page_count = 0
        self.current_page = 0
        self._page_cache = {}  # page_num -> PIL.Image

    def open(self, path):
        if not HAS_FITZ:
            raise RuntimeError("PyMuPDF (fitz) non installé. pip install pymupdf")
        self.doc = fitz.open(path)
        self.path = path
        self.page_count = len(self.doc)
        self.current_page = 0
        self._page_cache.clear()
        return self.page_count

    def close(self):
        if self.doc:
            self.doc.close()
            self.doc = None
        self._page_cache.clear()

    def get_page_image(self, page_num, dpi=150):
        """Rend une page en PIL.Image (RGB). Mis en cache."""
        if not self.doc or not (0 <= page_num < self.page_count):
            return None
        if page_num in self._page_cache:
            return self._page_cache[page_num]
        page = self.doc[page_num]
        mat = fitz.Matrix(dpi / 72, dpi / 72)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        data = pix.tobytes("png")
        from PIL import Image
        img = Image.open(io.BytesIO(data)).convert("RGB")
        # Garder max 4 pages en cache
        if len(self._page_cache) >= 4:
            oldest = next(iter(self._page_cache))
            del self._page_cache[oldest]
        self._page_cache[page_num] = img
        return img

    def crop_region(self, page_num, rel_box, dpi=150):
        """
        Découpe une région de la page.
        rel_box : (rx0, ry0, rx1, ry1) — coordonnées relatives [0..1] par rapport à l'image rendue.
        Retourne : PIL.Image du crop.
        """
        img = self.get_page_image(page_num, dpi)
        if img is None:
            return None
        w, h = img.size
        rx0, ry0, rx1, ry1 = rel_box
        x0, y0 = int(rx0 * w), int(ry0 * h)
        x1, y1 = int(rx1 * w), int(ry1 * h)
        x0, x1 = sorted([x0, x1])
        y0, y1 = sorted([y0, y1])
        # Marges minimales
        if x1 - x0 < 10 or y1 - y0 < 10:
            return None
        return img.crop((x0, y0, x1, y1))

    def ocr_zone_near_diagram(self, page_num, rel_box, dpi=150):
        """
        Fait l'OCR dans une bande au-dessous + au-dessus du rectangle sélectionné.
        Retourne (turn, confidence).
        """
        img = self.get_page_image(page_num, dpi)
        if img is None:
            return None, 0
        w, h = img.size
        rx0, ry0, rx1, ry1 = rel_box
        # Bandes : 5% au-dessus et en-dessous du diagramme
        band = 0.06
        y_above_top = max(0, ry0 - band)
        y_above_bot = ry0
        y_below_top = ry1
        y_below_bot = min(1.0, ry1 + band)

        for (yt, yb) in [(y_above_top, y_above_bot), (y_below_top, y_below_bot)]:
            region = (int(rx0 * w), int(yt * h), int(rx1 * w), int(yb * h))
            turn, conf = ocr_detect_turn(img, region)
            if turn is not None:
                return turn, conf

        # Si rien trouvé : OCR sur la plage entière
        return ocr_detect_turn(img)


# ─── Construction FEN depuis la grille 8×8 ───────────────────────────────────

def grid_to_fen(grid, turn='w'):
    """
    grid : liste 8x8 de BoardButton (avec .piece).
    Retourne (fen_string, erreurs).
    """
    rows = []
    has_K = has_k = False
    for r in range(8):
        empty = 0
        row_str = ""
        for c in range(8):
            p = grid[r][c].piece if hasattr(grid[r][c], 'piece') else grid[r][c]
            if p == 'K': has_K = True
            if p == 'k': has_k = True
            if p:
                if empty:
                    row_str += str(empty)
                    empty = 0
                row_str += p
            else:
                empty += 1
        if empty:
            row_str += str(empty)
        rows.append(row_str)

    pieces_part = "/".join(rows)
    fen = f"{pieces_part} {turn} - - 0 1"

    errors = []
    if not has_K:
        errors.append("Roi blanc manquant")
    if not has_k:
        errors.append("Roi noir manquant")

    # Vérif légalité via python-chess
    if not errors:
        try:
            board = chess.Board(fen)
            if not board.is_valid():
                errors.append("Position illégale (python-chess)")
        except Exception as e:
            errors.append(f"FEN invalide : {e}")

    return fen, errors


# ─── Analyse Stockfish + PV ──────────────────────────────────────────────────

def analyze_position_pv(stockfish_path, fen, max_halfmoves=12, depth=18):
    """
    Analyse une position et retourne une PV.
    max_halfmoves : nombre de demi-coups max dans la variante (défaut 12 = 6 coups complets).
    Retourne : {
        'score': str,        # "+1.25" ou "#3"
        'pv_san': list,      # liste de coups en SAN
        'pv_uci': list,
        'pv_text': str,      # texte lisible "1. e4 e5 2. d4..."
        'error': str|None
    }
    """
    result = {'score': '?', 'pv_san': [], 'pv_uci': [], 'pv_text': '', 'error': None}

    if not stockfish_path or not os.path.exists(stockfish_path.replace('"', '')):
        result['error'] = "Stockfish indisponible"
        return result

    sf_path = stockfish_path.replace('"', '')
    try:
        board = chess.Board(fen)
    except Exception as e:
        result['error'] = f"FEN invalide : {e}"
        return result

    try:
        engine = chess.engine.SimpleEngine.popen_uci(sf_path)
        info = engine.analyse(board, chess.engine.Limit(depth=depth))
        engine.quit()
    except Exception as e:
        result['error'] = f"Stockfish erreur : {e}"
        return result

    # Score
    sc = info.get("score")
    if sc:
        rel = sc.relative
        if rel.is_mate():
            m = rel.mate()
            result['score'] = f"#{'+'  if m > 0 else ''}{m}"
        else:
            cp = rel.score(mate_score=10000)
            result['score'] = f"{'+' if cp >= 0 else ''}{cp/100:.2f}"

    # PV
    pv_moves = info.get("pv", [])[:max_halfmoves]
    tmp_board = board.copy()
    san_list = []
    uci_list = []
    for move in pv_moves:
        try:
            san_list.append(tmp_board.san(move))
            uci_list.append(move.uci())
            tmp_board.push(move)
        except Exception:
            break

    result['pv_san'] = san_list
    result['pv_uci'] = uci_list

    # Texte lisible (numérotation)
    lines = []
    tmp_board2 = board.copy()
    move_num = tmp_board2.fullmove_number
    side = tmp_board2.turn  # chess.WHITE or chess.BLACK
    for i, san in enumerate(san_list):
        if side == chess.WHITE:
            lines.append(f"{move_num}. {san}")
        else:
            if i == 0:
                lines.append(f"{move_num}... {san}")
            else:
                lines.append(san)
            if i > 0:
                move_num += 1
        if side == chess.BLACK:
            move_num += 1
        side = not side

    result['pv_text'] = " ".join(lines)
    return result


# ─── Export PGN enrichi ───────────────────────────────────────────────────────

def save_pgn_exercise(book_name, exercise_num, fen, turn,
                       pv_analysis, tags_extra,
                       theme="", difficulty="", free_tags=""):
    """
    Écrit un exercice PGN complet (append) dans exports/<book>.pgn.
    pv_analysis : résultat de analyze_position_pv()
    tags_extra : dict de headers supplémentaires
    Retourne : (filename, pgn_text)
    """
    os.makedirs("exports", exist_ok=True)
    filename = f"exports/{book_name.replace(' ', '_')}.pgn"

    game = chess.pgn.Game()
    try:
        game.setup(chess.Board(fen))
    except Exception:
        game.setup(chess.Board())

    # Headers standard
    today = datetime.date.today().strftime("%Y.%m.%d")
    game.headers["Event"] = book_name
    game.headers["Site"] = f"Exercice {exercise_num}"
    game.headers["Round"] = str(exercise_num)
    game.headers["Date"] = today
    game.headers["White"] = "?"
    game.headers["Black"] = "?"
    game.headers["Result"] = "*"
    game.headers["SetUp"] = "1"
    game.headers["FEN"] = fen

    # Tags personnalisés
    if theme:
        game.headers["Theme"] = theme
    if difficulty:
        game.headers["Difficulty"] = difficulty
    if free_tags:
        game.headers["Tags"] = free_tags

    # Headers extra
    for k, v in (tags_extra or {}).items():
        game.headers[k] = str(v)

    # Ajout des coups PV en mainline
    score_txt = pv_analysis.get('score', '?')
    pv_san = pv_analysis.get('pv_san', [])
    pv_uci = pv_analysis.get('pv_uci', [])
    err = pv_analysis.get('error')

    if err:
        game.comment = f"[Erreur analyse: {err}]"
    else:
        # Commentaire sur le premier nœud
        game.comment = f"Score: {score_txt}"

    if pv_san:
        try:
            board = chess.Board(fen)
            node = game
            for san, uci in zip(pv_san, pv_uci):
                move = chess.Move.from_uci(uci)
                node = node.add_variation(move)
        except Exception:
            pass

    pgn_text = str(game)

    with open(filename, "a", encoding="utf-8") as f:
        f.write(pgn_text + "\n\n")

    return filename, pgn_text


def remove_last_pgn_exercise(book_name):
    """Supprime le dernier exercice du PGN (compatible avec chess_logic.remove_last_game)."""
    filename = f"exports/{book_name.replace(' ', '_')}.pgn"
    if not os.path.exists(filename):
        return False
    with open(filename, "r", encoding="utf-8") as f:
        content = f.read().rstrip()

    # Séparer par double-newline entre parties
    parts = re.split(r'\n\n(?=\[Event)', content)
    if len(parts) > 1:
        new_content = "\n\n".join(parts[:-1]) + "\n\n"
    else:
        new_content = ""

    if new_content.strip():
        with open(filename, "w", encoding="utf-8") as f:
            f.write(new_content)
    else:
        os.remove(filename)
    return True
