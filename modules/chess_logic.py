import chess
import chess.engine
import chess.pgn
import datetime
import os


class ChessLogic:
    def __init__(self, stockfish_path):
        self.stockfish_path = stockfish_path.replace('"', '')
        self.engine = None

    def start_engine(self):
        try:
            if not os.path.exists(self.stockfish_path): return False
            self.engine = chess.engine.SimpleEngine.popen_uci(self.stockfish_path)
            return True
        except:
            return False

    def analyze_position(self, fen, depth=15):
        board = chess.Board(fen)
        info = self.engine.analyse(board, chess.engine.Limit(depth=depth))
        score = info["score"].relative.score(mate_score=10000) / 100.0
        best_move = board.san(info["pv"][0])
        return score, best_move

    def save_to_pgn(self, fen, book_name, exercise_num, analysis_text):
        os.makedirs("exports", exist_ok=True)
        filename = f"exports/{book_name.replace(' ', '_')}.pgn"

        game = chess.pgn.Game()
        game.setup(fen)
        game.headers["Event"] = book_name
        game.headers["Site"] = f"Exercice {exercise_num}"
        game.comment = analysis_text

        # Mode 'a' (Append) : Ajoute à la suite, ne remplace pas !
        with open(filename, "a", encoding="utf-8") as pgn_file:
            print(game, file=pgn_file, end="\n\n")

    def remove_last_game(self, book_name):
        """Supprime la dernière partie du fichier PGN."""
        filename = f"exports/{book_name.replace(' ', '_')}.pgn"
        if not os.path.exists(filename): return

        with open(filename, "r", encoding="utf-8") as f:
            content = f.read().strip().split("\n\n\n")

        if len(content) > 1:
            new_content = "\n\n\n".join(content[:-1])
            with open(filename, "w", encoding="utf-8") as f:
                f.write(new_content + "\n\n\n")
        else:
            os.remove(filename)

    def stop_engine(self):
        if self.engine: self.engine.quit()